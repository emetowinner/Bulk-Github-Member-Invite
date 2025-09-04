from __future__ import annotations
import os
import threading
import time
import uuid
from dotenv import load_dotenv
from typing import Dict
from flask import Flask, request, jsonify, render_template
from flask.cli import load_dotenv
import requests
from utils import parse_emails, Job, InviteResult

GITHUB_API = "https://api.github.com"

app = Flask(__name__)

jobs: Dict[str, Job] = {}
jobs_lock = threading.Lock()

def get_token():
    load_dotenv()
    token = os.getenv("GITHUB_TOKEN")
    if not token:
        raise RuntimeError("GITHUB_TOKEN environment variable not set")
    return token


def resolve_team_id(org: str, team_slug: str) -> int | None:
    if not team_slug:
        return None
    r = requests.get(f"{GITHUB_API}/orgs/{org}/teams/{team_slug}", headers={"Authorization": f"Bearer {get_token()}", "Accept": "application/vnd.github+json"})
    if r.status_code == 200:
        return r.json().get('id')
    return None


def invite_email(org: str, email: str, team_slug: str | None) -> InviteResult:
    headers = {"Authorization": f"Bearer {get_token()}", "Accept": "application/vnd.github+json"}
    
    # GitHub's organization invitation endpoint for email invites
    # Note: This requires the token to have 'admin:org' scope and the user must be an org owner
    data = {"email": email, "role": "direct_member"}
    
    # Add team if specified
    if team_slug:
        team_id = resolve_team_id(org, team_slug)
        if team_id:
            data["team_ids"] = [team_id]
    
    # Use the correct GitHub API endpoint for organization invitations
    r = requests.post(f"{GITHUB_API}/orgs/{org}/invitations", json=data, headers=headers)
    
    # Debug logging
    print(f"DEBUG: Inviting {email} to {org} - Status: {r.status_code}")
    if r.status_code != 201:
        print(f"DEBUG: Response: {r.text[:500]}")
    
    if r.status_code in (201, 204):
        return InviteResult(email=email, status="invited", message="Invitation sent")
    elif r.status_code == 403:
        error_msg = "Permission denied. Ensure your token has 'admin:org' scope and you're an org owner."
        if 'rate limit' in r.text.lower():
            error_msg = "Rate limited by GitHub API"
        return InviteResult(email=email, status="failed", message=error_msg)
    elif r.status_code == 422:
        # User might already be invited or a member, or hit rate/quota limits
        try:
            error_details = r.json().get('errors', [{}])
            if error_details and 'code' in error_details[0]:
                if error_details[0]['code'] == 'already_invited':
                    return InviteResult(email=email, status="invited", message="Already invited")
                elif error_details[0]['code'] == 'already_member':
                    return InviteResult(email=email, status="invited", message="Already a member")
            
            # Check for common GitHub org limits
            full_response = r.json()
            error_msg = full_response.get('message', '')
            
            # Log full error for debugging
            print(f"DEBUG: Full 422 error for {email}: {full_response}")
            
            if 'quota' in error_msg.lower() or 'limit' in error_msg.lower():
                return InviteResult(email=email, status="failed", message="GitHub invitation quota/limit reached")
            
            # Check for specific GitHub organization limits
            if 'errors' in full_response:
                for error in full_response['errors']:
                    error_code = error.get('code', '')
                    error_field = error.get('field', '')
                    error_message = error.get('message', '')
                    
                    if error_code == 'unprocessable':
                        if 'invitation rate limit' in error_message.lower():
                            return InviteResult(email=email, status="failed", message="GitHub invitation rate limit exceeded - wait before retrying")
                        else:
                            return InviteResult(email=email, status="failed", message=f"Invalid email or org settings: {error_message}")
                    elif 'invitation' in error_message.lower() and 'limit' in error_message.lower():
                        return InviteResult(email=email, status="failed", message="Organization invitation limit reached")
                    elif 'rate' in error_message.lower():
                        return InviteResult(email=email, status="failed", message="Rate limit exceeded")
            
        except Exception as e:
            print(f"DEBUG: Error parsing 422 response: {e}")
            pass
        return InviteResult(email=email, status="failed", message=f"Validation error: {r.text[:500]}")
    elif r.status_code == 404:
        return InviteResult(email=email, status="failed", message="Organization not found or not accessible")
    else:
        return InviteResult(email=email, status="failed", message=f"HTTP {r.status_code}: {r.text[:100]}")


def worker(job_id: str):
    with jobs_lock:
        job = jobs[job_id]
    
    consecutive_failures = 0
    base_delay = 0.3
    
    for email in job.emails:
        if job.error:
            break
        try:
            res = invite_email(job.org, email, job.team_slug)
            
            # Reset consecutive failures on success
            if res.status == 'invited':
                consecutive_failures = 0
            else:
                consecutive_failures += 1
                
        except Exception as e:  # broad catch to record error per email
            res = InviteResult(email=email, status="failed", message=str(e))
            consecutive_failures += 1
            
        job.results.append(res)
        job.processed += 1
        if res.status == 'invited':
            job.successful += 1
        elif res.status == 'failed':
            job.failed += 1
            
        # Adaptive delay: increase delay if hitting failures (likely rate limits)
        if consecutive_failures > 5:
            delay = min(base_delay * (2 ** (consecutive_failures - 5)), 60.0)  # max 60s
            time.sleep(delay)
        elif 'invitation rate limit' in res.message.lower():
            # Hit GitHub's invitation rate limit - wait longer
            time.sleep(30.0)  # Wait 30 seconds for invitation rate limit
        else:
            time.sleep(base_delay)
            
        # Stop processing if we hit invitation rate limits specifically
        if 'invitation rate limit' in res.message.lower():
            job.error = "Hit GitHub invitation rate limit - try again later (limits reset hourly)"
            break
            
        # Stop processing if we hit too many consecutive failures (likely quota exceeded)
        if consecutive_failures > 10:
            job.error = "Too many consecutive failures - likely hit GitHub rate/quota limits"
            break
            
    job.done = True

@app.route('/', methods=['GET'])
def index():
    return render_template('index.html')

@app.route('/debug')
def debug_page():
    return '''
    <html>
    <head><title>Debug GitHub API</title></head>
    <body>
        <h2>Debug GitHub Invitation API</h2>
        <form action="/debug-invite" method="post">
            <p>Organization: <input name="org" value="DataraFlow" required></p>
            <p>Email: <input name="email" value="test@example.com" required></p>
            <p><button type="submit">Test Invite</button></p>
        </form>
        
        <h3>Test Token</h3>
        <p><a href="/test-token">Check Token Permissions</a></p>
    </body>
    </html>
    '''

@app.route('/test-token')
def test_token():
    """Test endpoint to verify token permissions"""
    try:
        token = get_token()
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
        
        # Test user info
        user_r = requests.get(f"{GITHUB_API}/user", headers=headers)
        if user_r.status_code != 200:
            return jsonify({"error": f"Token invalid: {user_r.status_code}"}), 400
            
        user_info = user_r.json()
        
        # Test org access (use first org from upload form)
        return jsonify({
            "user": user_info.get('login'),
            "token_scopes": user_r.headers.get('X-OAuth-Scopes', 'Not available'),
            "rate_limit_remaining": user_r.headers.get('X-RateLimit-Remaining'),
            "message": "Token appears valid. Test with specific org in main form."
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/test-invite', methods=['POST'])
def test_invite():
    """Test a single invitation to debug issues"""
    org = request.form.get('org', '').strip()
    email = request.form.get('email', '').strip()
    
    if not org or not email:
        return jsonify({"error": "Both org and email required"}), 400
        
    try:
        result = invite_email(org, email, None)
        return jsonify(result.__dict__)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/debug-invite', methods=['POST'])
def debug_invite():
    """Debug endpoint to see full GitHub API response"""
    org = request.form.get('org', '').strip()
    email = request.form.get('email', '').strip()
    
    if not org or not email:
        return jsonify({"error": "Both org and email required"}), 400
        
    try:
        headers = {"Authorization": f"Bearer {get_token()}", "Accept": "application/vnd.github+json"}
        data = {"email": email, "role": "direct_member"}
        
        r = requests.post(f"{GITHUB_API}/orgs/{org}/invitations", json=data, headers=headers)
        
        return jsonify({
            "status_code": r.status_code,
            "headers": dict(r.headers),
            "response": r.text,
            "request_data": data
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/upload', methods=['POST'])
def upload():
    org = request.form.get('org', '').strip()
    team = request.form.get('team', '').strip() or None
    file = request.files.get('file')
    if not org:
        return jsonify({"error": "Organization is required"}), 400
    if not file:
        return jsonify({"error": "CSV file required"}), 400
    emails = parse_emails(file.read())
    if not emails:
        return jsonify({"error": "No valid emails found"}), 400
    job_id = uuid.uuid4().hex
    job = Job(id=job_id, org=org, team_slug=team, emails=emails)
    with jobs_lock:
        jobs[job_id] = job
    t = threading.Thread(target=worker, args=(job_id,), daemon=True)
    t.start()
    return jsonify({"job_id": job_id, "count": len(emails)})

@app.route('/status/<job_id>')
def status(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job:
        return jsonify({"error": "Job not found"}), 404
    return jsonify({
        "id": job.id,
        "org": job.org,
        "team": job.team_slug,
        "processed": job.processed,
        "total": len(job.emails),
        "successful": job.successful,
        "failed": job.failed,
        "done": job.done,
        "error": job.error,
        "results": [r.__dict__ for r in job.results][-50:]  # last 50 for brevity
    })

if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=int(os.getenv('PORT', '5000')))
