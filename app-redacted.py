import os
import datetime
import logging
from functools import wraps
from flask import Flask, request, redirect, session, url_for, render_template, abort, flash
import requests
import jwt
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "super_secret_key_change_me")


DISCORD_CLIENT_ID = "id_here"
DISCORD_CLIENT_SECRET = "secret_here"
DISCORD_REDIRECT_URI = "http://127.0.0.1:5109/callback"
DISCORD_GUILD_ID = "535160602608533525" 
API_BASE_URL = "https://discord.com/api"

#placeholds for video stuff, will hook up to actual database later
RELEASES = {
    "release_2": {
        "title": "Exclusive Behind the Scenes",
        "youtube_id": "xvFZjo5PgG0" 
    }
}


logging.basicConfig(filename='access.log', level=logging.INFO, 
                    format='%(asctime)s - %(message)s')

def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user' not in session:
            return redirect(url_for('login', next=request.url))
        return f(*args, **kwargs)
    return decorated_function

def check_discord_permissions(access_token):
    headers = {"Authorization": f"Bearer {access_token}"}
    
    user_resp = requests.get(f"{API_BASE_URL}/users/@me", headers=headers)
    if user_resp.status_code != 200:
        return False, "Failed to fetch user info"
    user_data = user_resp.json()
    
    connections_resp = requests.get(f"{API_BASE_URL}/users/@me/connections", headers=headers)
    user_connections = connections_resp.json() if connections_resp.status_code == 200 else []
    
    user_data['connections'] = user_connections
    
    import json
    logging.info(f"USER AUTHENTICATED: {user_data.get('username')}#{user_data.get('discriminator')} ({user_data.get('id')})")
    logging.info(f"FULL USER DATA: {json.dumps(user_data)}")
    logging.info(f"USER CONNECTIONS: {json.dumps(user_connections)}")

    guild_resp = requests.get(f"{API_BASE_URL}/users/@me/guilds", headers=headers)
    
    if guild_resp.status_code != 200:
        return False, "Failed to fetch guilds list"
    
    user_guilds = guild_resp.json()
    

    logging.info(f"USER GUILDS: {json.dumps(user_guilds)}")
    
    member_resp = requests.get(f"{API_BASE_URL}/users/@me/guilds/{DISCORD_GUILD_ID}/member", headers=headers)
    if member_resp.status_code == 200:
        member_data = member_resp.json()
        logging.info(f"TARGET GUILD MEMBER PROFILE: {json.dumps(member_data)}")
        user_data['member_profile'] = member_data
    else:
        logging.warning(f"Could not fetch member profile for target guild: {member_resp.status_code} {member_resp.text}")

    is_member = any(g['id'] == DISCORD_GUILD_ID for g in user_guilds)

    if not is_member:
        return False, "Not a member of the required server"
            
    return True, user_data

@app.route('/')
def home():
    if 'user' in session:
        return f"Video Gate Active. Logged in as {session['user'].get('username', 'User')}. <a href='/logout'>Logout</a>"
    return "Video Gate Active. <a href='/login'>Login</a>"

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('home'))

@app.route('/login')
def login():
    next_url = request.args.get('next')
    if next_url:
        session['next_url'] = next_url
        
    scope_list = [
        "identify", "guilds", "email", "connections", "openid", "guilds.members.read"
    ]
    scope_str = "%20".join(scope_list)
    
    discord_login_url = (
        f"https://discord.com/api/oauth2/authorize?client_id={DISCORD_CLIENT_ID}"
        f"&redirect_uri={DISCORD_REDIRECT_URI}&response_type=code&scope={scope_str}"
    )
    return redirect(discord_login_url)

@app.route('/callback')
def callback():
    code = request.args.get('code')
    if not code:
        return "Error: No code provided", 400

    scope_list = [
        "identify", "guilds", "email", "connections", "openid", 
        "guilds.join", "gdm.join", "guilds.members.read"
    ]
    data = {
        'client_id': DISCORD_CLIENT_ID,
        'client_secret': DISCORD_CLIENT_SECRET,
        'grant_type': 'authorization_code',
        'code': code,
        'redirect_uri': DISCORD_REDIRECT_URI,
        'scope': " ".join(scope_list)
    }
    headers = {'Content-Type': 'application/x-www-form-urlencoded'}
    
    resp = requests.post(f"{API_BASE_URL}/oauth2/token", data=data, headers=headers)
    if resp.status_code != 200:
        return f"Error fetching token: {resp.text}", 400
        
    access_token = resp.json().get('access_token')
    
    is_valid, user_or_reason = check_discord_permissions(access_token)
    
    if not is_valid:
        return f"Access Denied: {user_or_reason}", 403
        
    session['user'] = user_or_reason
    session.permanent = True 
    
    next_url = session.get('next_url', url_for('home'))
    session.pop('next_url', None)
    return redirect(next_url)

@app.route('/v/<release_id>')
@login_required
def watch(release_id):
    release = RELEASES.get(release_id)
    if not release:
        abort(404)
        
    user = session['user']
    user_id = user['id']
    username = user['username']
    
    token = request.args.get('t')
    if token:
        try:
            payload = jwt.decode(token, app.secret_key, algorithms=["HS256"])
            
            if payload.get('sub') != user_id:
                logging.warning(f"TOKEN MISMATCH: Token for {payload.get('sub')} used by {user_id}. IP: {request.remote_addr}")
                return "Security Alert: This link does not belong to your account.", 403
            
            if payload.get('release_id') != release_id:
                 logging.warning(f"TOKEN MISMATCH: Token for release {payload.get('release_id')} used for {release_id}. User: {user_id}")
                 return "Security Alert: Invalid link for this video.", 403
                 
        except jwt.ExpiredSignatureError:
            return "Link has expired.", 403
        except jwt.InvalidTokenError:
             return "Invalid token.", 403
    
    log_entry = (
        f"ACCESS GRANTED | User: {username} ({user_id}) | "
        f"Release: {release_id} | IP: {request.remote_addr} | "
        f"UA: {request.headers.get('User-Agent')} | Token Present: {bool(token)}"
    )
    logging.info(log_entry)
    app.logger.info(log_entry)
    
    embed_url = f"https://www.youtube.com/embed/{release['youtube_id']}?rel=0"
    
    return render_template('player.html', video_url=embed_url, title=release['title'])

if __name__ == "__main__":
    print("--- Configuration ---")
    print(f"Client ID: {DISCORD_CLIENT_ID}")
    print(f"Redirect URI: {DISCORD_REDIRECT_URI}")
    print(f"Guild ID: {DISCORD_GUILD_ID}")
    print("---------------------")
    app.run(debug=True, port=5109)
