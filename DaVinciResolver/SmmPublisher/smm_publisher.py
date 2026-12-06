"""SmmPublisher - publish form and uploader for YouTube and Instagram Reels (Python standard library only).

  smm_publisher.py form   <state.json> <result.json>   form prefilled with the cover title
  smm_publisher.py upload <job.json>                   uploads with a progress window
"""
import base64
import datetime as dt
import hashlib
import http.client
import http.server
import json
import os
import queue
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(_HERE, "..", "..", "PipelineService"), os.path.join(_HERE, "..", "Pipeline")):
    if os.path.isfile(os.path.join(_p, "pipeline_core.py")) and os.path.abspath(_p) not in sys.path:
        sys.path.insert(0, os.path.abspath(_p))
import pipeline_core as pcore  # noqa: E402

# Plugin work folder: Documents\DaVinci\Plugins\SmmPublisher (client_secret.json, channels\ outside the pipeline).
DATA_DIR = pcore.Paths.plugin_dir("SmmPublisher")
CLIENT_FILE = os.path.join(DATA_DIR, "client_secret.json")
OLD_CLIENT_FILE = os.path.join(os.environ.get("APPDATA") or "", "YouTubePublish", "client_secret.json")
CHANNELS_DIR = os.path.join(DATA_DIR, "channels")  # <channel id>.json: title, handle, OAuth token
INSTAGRAM_DIR = os.path.join(DATA_DIR, "instagram")  # <user id>.json: username, access token
PROFILES_DIR = os.path.join(DATA_DIR, "projects")

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/youtube"
API = "https://www.googleapis.com/youtube/v3"
UPLOAD_API = "https://www.googleapis.com/upload/youtube/v3"
CHUNK = 8 * 1024 * 1024  # multiple of 256 KB

# Instagram API with Instagram Login (professional account, no Facebook Page needed).
IG_VERSION = "v23.0"
IG_API = "https://graph.instagram.com/" + IG_VERSION
FB_API = "https://graph.facebook.com/" + IG_VERSION  # tokens from Facebook / Unified login (EAA...)
IG_UPLOAD_API = "https://rupload.facebook.com/ig-api-upload/" + IG_VERSION
IG_REFRESH_URL = "https://graph.instagram.com/refresh_access_token"
IG_REFRESH_DAYS = 7  # long-lived tokens live 60 days; refreshing extends them
CAPTION_MAX = 2200
HASHTAGS_MAX = 30

CATEGORIES = [("Education", "27"), ("Howto & Style", "26"), ("People & Blogs", "22"),
              ("Science & Technology", "28"), ("Entertainment", "24")]
PRIVACY = ["public", "unlisted", "private"]
DEFAULTS = {"description": "", "tags": "", "playlist": "", "category": "27", "privacy": "public",
            "schedule": "", "language": "ru", "made_for_kids": False, "synthetic": False, "notify": True,
            "channel": "", "youtube": True, "instagram": False, "instagram_account": ""}


# ---------------------------------------------------------------- metadata

def parse_tags(text):
    tags, seen = [], set()
    for t in re.split(r"[,\n]", text or ""):
        t = t.strip().lstrip("#").strip()
        if t and t.lower() not in seen:
            seen.add(t.lower())
            tags.append(t)
    return tags


def tags_length(tags):
    # YouTube counts quotes around tags with spaces and the separating commas
    return sum(len(t) + (2 if " " in t else 0) for t in tags) + max(len(tags) - 1, 0)


def parse_schedule(text):
    """'YYYY-MM-DD HH:MM' local time -> RFC 3339 UTC, or None."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        local = dt.datetime.strptime(text, "%Y-%m-%d %H:%M").astimezone()
    except ValueError:
        raise ValueError("Schedule must look like 2026-12-01 18:00")
    if local <= dt.datetime.now().astimezone():
        raise ValueError("Schedule time is in the past")
    return local.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean_text(s):
    return (s or "").replace("<", "‹").replace(">", "›").strip()


def validate(fields):
    """Form fields -> upload job. Raises ValueError with a user-facing message."""
    title = " ".join(clean_text(fields["title"]).split())
    if not title:
        raise ValueError("Title is empty")
    if len(title) > 100:
        raise ValueError("Title is %d characters, max 100" % len(title))
    description = clean_text(fields["description"])
    if len(description.encode("utf-8")) > 5000:
        raise ValueError("Description is longer than 5000 bytes")
    tags = parse_tags(fields["tags"])
    if tags_length(tags) > 500:
        raise ValueError("Tags are %d characters, max 500" % tags_length(tags))
    if fields["privacy"] not in PRIVACY:
        raise ValueError("Unknown privacy: %s" % fields["privacy"])
    job = {
        "title": title,
        "description": description,
        "tags": tags,
        "category": fields["category"],
        "privacy": fields["privacy"],
        "publish_at": parse_schedule(fields["schedule"]),
        "language": fields["language"].strip(),
        "made_for_kids": bool(fields["made_for_kids"]),
        "synthetic": bool(fields["synthetic"]),
        "notify": bool(fields["notify"]),
        "playlist": fields["playlist"].strip(),
        "youtube": bool(fields.get("youtube", True)),
        "instagram": bool(fields.get("instagram")),
    }
    if not job["youtube"] and not job["instagram"]:
        raise ValueError("Turn on YouTube, Instagram or both under 'Publish to'.")
    if job["instagram"]:
        caption = build_caption(job)
        if len(caption) > CAPTION_MAX:
            raise ValueError("Instagram caption (title + description + hashtags) is %d characters, max %d"
                             % (len(caption), CAPTION_MAX))
        if len(caption_hashtags(job["tags"])) > HASHTAGS_MAX:
            raise ValueError("Instagram allows at most %d hashtags (tags)" % HASHTAGS_MAX)
    return job


def caption_hashtags(tags):
    out = []
    for t in tags:
        h = re.sub(r"\W+", "", t)
        if h:
            out.append("#" + h)
    return out


def build_caption(job):
    """Instagram caption: title, description, then the tags as hashtags."""
    parts = [job["title"], job["description"], " ".join(caption_hashtags(job["tags"]))]
    return "\n\n".join(p for p in parts if p)


def build_metadata(job):
    snippet = {"title": job["title"], "description": job["description"], "categoryId": job["category"]}
    if job["tags"]:
        snippet["tags"] = job["tags"]
    if job["language"]:
        snippet["defaultLanguage"] = job["language"]
        snippet["defaultAudioLanguage"] = job["language"]
    status = {
        "privacyStatus": job["privacy"],
        "selfDeclaredMadeForKids": job["made_for_kids"],
        "containsSyntheticMedia": job["synthetic"],
        "embeddable": True,
        "license": "youtube",
    }
    if job.get("publish_at"):
        status["privacyStatus"] = "private"  # required by YouTube for scheduled videos
        status["publishAt"] = job["publish_at"]
    return {"snippet": snippet, "status": status}


def profile_path(project):
    return os.path.join(PROFILES_DIR, re.sub(r'[\\/:*?"<>|]+', "_", project) + ".json")


def load_profile(project):
    try:
        with open(profile_path(project), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_profile(project, fields):
    os.makedirs(PROFILES_DIR, exist_ok=True)
    keep = {k: v for k, v in fields.items() if k != "schedule"}
    keep["published"] = load_profile(project).get("published", {})  # where each timeline went (not a form field)
    with open(profile_path(project), "w", encoding="utf-8") as f:
        json.dump(keep, f, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------- OAuth

class ApiError(Exception):
    def __init__(self, code, body):
        self.code = code
        try:
            msg = json.loads(body)["error"]["message"]
        except Exception:
            msg = (body or "")[:300]
        super().__init__("HTTP %s: %s" % (code, msg))


def post_form(url, data):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(),
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def install_client_file(path):
    """Checks a Google OAuth client JSON and copies it into the work folder as client_secret.json."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    c = data.get("installed") or data.get("web") or {}
    if not c.get("client_id") or not c.get("client_secret"):
        raise ValueError("This is not a Google OAuth client file (no client_id / client_secret).")
    os.makedirs(DATA_DIR, exist_ok=True)
    shutil.copyfile(path, CLIENT_FILE)


def channel_path(channel_id):
    return os.path.join(CHANNELS_DIR, channel_id + ".json")


def list_channels():
    """Channels signed in so far (one OAuth token per channel)."""
    out = []
    if os.path.isdir(CHANNELS_DIR):
        for name in os.listdir(CHANNELS_DIR):
            try:
                with open(os.path.join(CHANNELS_DIR, name), encoding="utf-8") as f:
                    out.append(json.load(f))
            except (OSError, ValueError):
                pass
    return sorted(out, key=lambda c: c.get("title", "").lower())


REVOKE_URL = "https://oauth2.googleapis.com/revoke"


def forget_channel(path):
    """Removes a channel sign-in: revokes its token at Google (best effort) and deletes the token file."""
    try:
        with open(path, encoding="utf-8") as f:
            token = json.load(f).get("token") or {}
        t = token.get("refresh_token") or token.get("access_token")
        if t:
            post_form(REVOKE_URL, {"token": t})
    except Exception:
        pass  # already invalid / offline: deleting the file is what matters
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def channel_label(c):
    return "%s  (%s)" % (c.get("title") or c["id"], c.get("handle") or c["id"])


class Auth:
    """OAuth token of one YouTube channel. At sign-in Google asks which channel (brand account) to use."""

    def __init__(self, channel=None, store=None):
        """store = token file of one pipeline language (Channel_<name>\\_Settings\\Publish\\<Lang>.json)."""
        self.store = store
        if not os.path.isfile(CLIENT_FILE):
            raise RuntimeError("Google OAuth file is not set.\n\nIn the SmmPublisher form click 'Choose file...' next to "
                               "'Google OAuth file' and pick the client_secret_....json downloaded from Google Cloud.")
        with open(CLIENT_FILE, encoding="utf-8") as f:
            c = json.load(f)
        c = c.get("installed") or c.get("web") or c
        self.client_id, self.client_secret = c["client_id"], c.get("client_secret", "")
        self.channel, self.info, self.token = channel, {}, {}
        path = store if store else (channel_path(channel) if channel else None)
        if path and os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                self.info = json.load(f)
            self.token = self.info.pop("token", {})
            self.channel = self.channel or self.info.get("id")
        self.lock = threading.Lock()

    def access_token(self):
        with self.lock:
            if self.token.get("access_token") and self.token.get("expires_at", 0) > time.time() + 60:
                return self.token["access_token"]
            if self.token.get("refresh_token"):
                try:
                    self._apply(post_form(TOKEN_URL, {
                        "client_id": self.client_id, "client_secret": self.client_secret,
                        "refresh_token": self.token["refresh_token"], "grant_type": "refresh_token"}))
                    self._save()
                    return self.token["access_token"]
                except urllib.error.HTTPError as e:
                    if e.code not in (400, 401):  # invalid_grant -> sign in again
                        raise
                    self.token = {}
            self._sign_in()
            return self.token["access_token"]

    def add_channel(self):
        """Browser sign-in for a new channel; returns its info."""
        with self.lock:
            self.channel, self.info, self.token = None, {}, {}
            self._sign_in()
            return self.info

    def invalidate(self):
        self.token["expires_at"] = 0

    def _apply(self, resp):
        self.token["access_token"] = resp["access_token"]
        self.token["expires_at"] = time.time() + int(resp.get("expires_in", 3600))
        if resp.get("refresh_token"):
            self.token["refresh_token"] = resp["refresh_token"]

    def _save(self):
        if not self.channel:
            return
        path = self.store or channel_path(self.channel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(dict(self.info, token=self.token), f, ensure_ascii=False, indent=2)

    def _whoami(self):
        req = urllib.request.Request(API + "/channels?part=snippet&mine=true",
                                     headers={"Authorization": "Bearer " + self.token["access_token"]})
        with urllib.request.urlopen(req, timeout=60) as r:
            items = json.load(r).get("items") or []
        if not items:
            raise RuntimeError("The account you picked has no YouTube channel.")
        sn = items[0]["snippet"]
        return {"id": items[0]["id"], "title": sn.get("title", ""), "handle": sn.get("customUrl", "")}

    def _sign_in(self):
        self._apply(self._authorize())
        me = self._whoami()
        if self.channel and me["id"] != self.channel:
            self.token = {}
            raise RuntimeError("You picked '%s', but this upload goes to '%s'. Sign in again and choose that channel."
                               % (me["title"], self.info.get("title") or self.channel))
        self.channel, self.info = me["id"], me
        self._save()

    def _authorize(self):
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(16)
        result = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                if "code" in q or "error" in q:
                    result.update({k: v[0] for k, v in q.items()})
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write("<h3>SmmPublisher: done, you can close this tab.</h3>".encode())

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        server.timeout = 1
        redirect = "http://127.0.0.1:%d" % server.server_port
        webbrowser.open(AUTH_URL + "?" + urllib.parse.urlencode({
            "client_id": self.client_id, "redirect_uri": redirect, "response_type": "code",
            "scope": SCOPE, "access_type": "offline", "prompt": "select_account consent", "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256"}))
        deadline = time.time() + 300
        try:
            while "code" not in result and "error" not in result and time.time() < deadline:
                server.handle_request()
        finally:
            server.server_close()
        if result.get("state") != state or "code" not in result:
            raise RuntimeError("Google sign-in failed: %s" % result.get("error", "timed out"))
        return post_form(TOKEN_URL, {
            "code": result["code"], "client_id": self.client_id, "client_secret": self.client_secret,
            "redirect_uri": redirect, "grant_type": "authorization_code", "code_verifier": verifier})


# ---------------------------------------------------------------- Instagram

def ig_request(method, url, params):
    data = None
    if method == "GET":
        url += "?" + urllib.parse.urlencode(params)
    else:
        data = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise ApiError(e.code, e.read().decode("utf-8", "replace")) from None


def ig_account_path(uid):
    return os.path.join(INSTAGRAM_DIR, uid + ".json")


def list_ig_accounts():
    out = []
    if os.path.isdir(INSTAGRAM_DIR):
        for name in os.listdir(INSTAGRAM_DIR):
            try:
                with open(os.path.join(INSTAGRAM_DIR, name), encoding="utf-8") as f:
                    out.append(json.load(f))
            except (OSError, ValueError):
                pass
    return sorted(out, key=lambda a: a.get("username", "").lower())


def ig_account_label(a):
    return "@" + (a.get("username") or a["id"])


class NeedIgId(RuntimeError):
    """A Facebook-type token that doesn't say which Instagram account it is for."""


META_APP_ID = "2595186057652361"
META_LOGIN_CONFIG_ID = "1179028341306039"
META_REDIRECT_URI = "https://example.com/smmpublisher"
META_APP_FILE = os.path.join(DATA_DIR, "instagram_app.json")


def meta_app_secret():
    try:
        with open(META_APP_FILE, encoding="utf-8") as f:
            return json.load(f).get("app_secret", "")
    except (OSError, ValueError):
        return ""


def save_meta_app_secret(secret):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(META_APP_FILE, "w", encoding="utf-8") as f:
        json.dump({"app_secret": "".join(secret.split())}, f)


def meta_login_url(state):
    return "https://www.facebook.com/" + IG_VERSION + "/dialog/oauth?" + urllib.parse.urlencode({
        "client_id": META_APP_ID, "config_id": META_LOGIN_CONFIG_ID, "redirect_uri": META_REDIRECT_URI,
        "response_type": "code", "state": state})


def meta_token_from_redirect(pasted, state):
    """Turns the address the browser landed on into a long-lived Facebook user token."""
    q = urllib.parse.parse_qs(urllib.parse.urlparse((pasted or "").strip()).query)
    if "error" in q:
        raise RuntimeError("Sign-in was cancelled: %s" % q.get("error_description", q["error"])[0])
    code = (q.get("code") or [""])[0]
    if not code:
        raise RuntimeError("The pasted address has no 'code=' part. Paste the whole address from the browser.")
    if (q.get("state") or [""])[0] not in (state, "setup"):
        raise RuntimeError("The pasted address is from another sign-in. Click 'Sign in with Facebook...' again.")
    secret = meta_app_secret()
    try:
        short = ig_request("GET", FB_API + "/oauth/access_token", {
            "client_id": META_APP_ID, "client_secret": secret, "redirect_uri": META_REDIRECT_URI, "code": code})
        long_ = ig_request("GET", FB_API + "/oauth/access_token", {
            "grant_type": "fb_exchange_token", "client_id": META_APP_ID, "client_secret": secret,
            "fb_exchange_token": short["access_token"]})
    except ApiError as e:
        raise RuntimeError("Facebook didn't accept the sign-in (HTTP %s). If the app secret is wrong, "
                           "delete %s and sign in again." % (e.code, META_APP_FILE)) from None
    return long_.get("access_token") or short["access_token"]


def add_ig_account(token, ig_id=""):
    """Checks a token from the Meta app dashboard and saves the account it belongs to."""
    token = "".join((token or "").split()).strip("\"'")
    if token.lower().startswith("access_token="):
        token = token.split("=", 1)[1]
    if not token:
        raise ValueError("The access token is empty.")
    uid, username, api, errors = None, "", None, []
    # 1) Instagram Login token (IGAA...): graph.instagram.com
    try:
        me = ig_request("GET", IG_API + "/me", {"fields": "user_id,username", "access_token": token})
        uid, username, api = str(me.get("user_id") or me["id"]), me.get("username", ""), IG_API
    except ApiError as e:
        errors.append("graph.instagram.com: %s" % e)
    # 2) Facebook / Unified login token (EAA...): the Instagram account by its ID, or one linked to a Page
    ig_id = "".join(ch for ch in (ig_id or "") if ch.isdigit())
    if not uid and ig_id:
        try:
            me = ig_request("GET", "%s/%s" % (FB_API, ig_id), {"fields": "id,username", "access_token": token})
            uid, username, api = str(me["id"]), me.get("username", ""), FB_API
        except ApiError as e:
            errors.append("graph.facebook.com /%s: %s" % (ig_id, e))
    if not uid and not ig_id:
        try:
            pages = ig_request("GET", FB_API + "/me/accounts", {
                "fields": "instagram_business_account{id,username}", "access_token": token})
            for page in pages.get("data", []):
                ig = page.get("instagram_business_account")
                if ig:
                    uid, username, api = str(ig["id"]), ig.get("username", ""), FB_API
                    break
            if not uid:
                errors.append("graph.facebook.com /me/accounts: no Page with a linked Instagram account")
        except ApiError as e:
            errors.append("graph.facebook.com /me/accounts: %s" % e)
    if not uid and not ig_id and not any("Cannot parse" in e for e in errors[1:]):
        raise NeedIgId("\n".join(errors))
    if not uid:
        raise RuntimeError("This token doesn't open an Instagram account.\n\n" + "\n".join(errors) +
                           "\n\nGenerate a new token in the Meta app (Generate token next to the account) and paste "
                           "all of it.")
    info = {"id": uid, "username": username, "api": api, "token": token, "refreshed_at": time.time()}
    os.makedirs(INSTAGRAM_DIR, exist_ok=True)
    with open(ig_account_path(uid), "w", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False, indent=2)
    return info


class IgAccount:
    """Long-lived token of one Instagram professional account, refreshed every few days."""

    def __init__(self, uid):
        try:
            with open(ig_account_path(uid), encoding="utf-8") as f:
                self.info = json.load(f)
        except (OSError, ValueError):
            raise RuntimeError("Instagram account is not added - click 'Add account...' in the SmmPublisher form.")
        self.id = self.info["id"]
        self.api = self.info.get("api") or IG_API

    def token(self):
        if self.api == IG_API and time.time() - self.info.get("refreshed_at", 0) > IG_REFRESH_DAYS * 86400:
            try:
                r = ig_request("GET", IG_REFRESH_URL, {"grant_type": "ig_refresh_token",
                                                       "access_token": self.info["token"]})
                self.info.update(token=r["access_token"], refreshed_at=time.time())
                with open(ig_account_path(self.id), "w", encoding="utf-8") as f:
                    json.dump(self.info, f, ensure_ascii=False, indent=2)
            except Exception:
                pass  # keep the old token; a real failure shows up on the next call
        return self.info["token"]

    def check(self):
        try:
            ig_request("GET", "%s/%s" % (self.api, self.id), {"fields": "username", "access_token": self.token()})
        except ApiError as e:
            raise RuntimeError("Instagram @%s: %s\n\nIf the token expired, generate a new one in the Meta app "
                               "and click 'Add account...' again." % (self.info.get("username"), e))


def find_ffmpeg():
    try:
        with open(os.path.join(DATA_DIR, "config.json"), encoding="utf-8") as f:
            configured = json.load(f).get("ffmpeg")
    except (OSError, ValueError):
        configured = None
    import glob
    found = glob.glob(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages",
                                   "Gyan.FFmpeg*", "*", "bin", "ffmpeg.exe"))
    for p in (configured, shutil.which("ffmpeg"), r"C:\ffmpeg\bin\ffmpeg.exe", *found):
        if p and os.path.isfile(p):
            return p
    return None


def prepare_reel(video):
    """Instagram's transcoder rejects some Resolve renders: re-encode to H.264 High 30 fps CFR ~6 Mbps + AAC 128k, faststart, no timecode track."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return video
    out = os.path.splitext(video)[0] + "_reel.mp4"
    r = subprocess.run([ffmpeg, "-y", "-v", "error", "-i", video, "-map", "0:v:0", "-map", "0:a:0?",
                        "-c:v", "libx264", "-profile:v", "high", "-preset", "medium", "-pix_fmt", "yuv420p",
                        "-r", "30", "-fps_mode", "cfr", "-b:v", "6M", "-maxrate", "8M", "-bufsize", "12M", "-g", "60",
                        "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                        "-write_tmcd", "0", "-movflags", "+faststart", out],
                       capture_output=True, text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return out if r.returncode == 0 and os.path.isfile(out) and os.path.getsize(out) > 0 else video


def _ig_upload(url, path, token, progress):
    size = os.path.getsize(path)
    u = urllib.parse.urlsplit(url)
    conn = http.client.HTTPSConnection(u.netloc, timeout=300)
    try:
        conn.putrequest("POST", u.path + ("?" + u.query if u.query else ""))
        for k, v in (("Authorization", "OAuth " + token), ("offset", "0"), ("file_size", str(size)),
                     ("Content-Length", str(size))):
            conn.putheader(k, v)
        conn.endheaders()
        sent = 0
        with open(path, "rb") as f:
            while True:
                block = f.read(1024 * 1024)
                if not block:
                    break
                conn.send(block)
                sent += len(block)
                progress(sent, size)
        r = conn.getresponse()
        body = r.read().decode("utf-8", "replace")
        if r.status != 200:
            raise ApiError(r.status, body)
    finally:
        conn.close()


def post_reel(job, progress, status):
    """Creates a Reel container, uploads the file, waits for processing, publishes. Returns (media id, link)."""
    acc = IgAccount(job.get("instagram_account", ""))
    if job.get("publish_at"):  # the API can't schedule: keep the window open and post on time
        when = dt.datetime.strptime(job["publish_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        while dt.datetime.now(dt.timezone.utc) < when:
            status("Instagram: waiting until %s to post (keep this window open)..."
                   % when.astimezone().strftime("%Y-%m-%d %H:%M"))
            time.sleep(min(30, max(1, (when - dt.datetime.now(dt.timezone.utc)).total_seconds())))
    status("Instagram: creating Reel...")
    c = ig_request("POST", acc.api + "/%s/media" % acc.id, {
        "media_type": "REELS", "upload_type": "resumable", "caption": build_caption(job),
        "share_to_feed": "true", "access_token": acc.token()})
    container = c["id"]
    status("Instagram: preparing video (re-encoding)...")
    video = prepare_reel(job["video"])
    upload_error = None
    upload_failed_at = 0
    for attempt in range(4):
        status("Instagram: uploading video..." if not attempt else "Instagram: uploading video (try %d)..." % (attempt + 1))
        try:
            _ig_upload(c.get("uri") or "%s/%s" % (IG_UPLOAD_API, container), video, acc.token(), progress)
            break
        except (OSError, http.client.HTTPException, ApiError) as e:
            if isinstance(e, ApiError) and "ProcessingFailedError" in str(e):
                upload_error = e
                upload_failed_at = time.time()
                break
            if attempt == 3 or (isinstance(e, ApiError) and 400 <= e.code < 500 and e.code != 429):
                raise
            time.sleep(10 * (attempt + 1))
    deadline = time.time() + 30 * 60
    while True:
        status("Instagram: processing video...")
        s = ig_request("GET", acc.api + "/" + container, {"fields": "status_code,status", "access_token": acc.token()})
        code = s.get("status_code")
        if upload_error and code == "IN_PROGRESS" and time.time() > upload_failed_at + 120:
            raise RuntimeError("Instagram refused the upload (%s). Instagram's API currently rejects some longer Reels; "
                               "a shorter cut (about 30-40 s) uploads fine." % upload_error)
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError("Instagram rejected the video: %s%s" % (
                s.get("status") or code, " (upload: %s)" % upload_error if upload_error else ""))
        if time.time() > deadline:
            raise RuntimeError("Instagram is still processing the video after 30 minutes.")
        time.sleep(5)
    status("Instagram: publishing...")
    media_id = ig_request("POST", acc.api + "/%s/media_publish" % acc.id,
                          {"creation_id": container, "access_token": acc.token()})["id"]
    try:
        link = ig_request("GET", acc.api + "/" + media_id, {"fields": "permalink", "access_token": acc.token()})["permalink"]
    except Exception:
        link = "https://www.instagram.com/%s/" % acc.info.get("username", "")
    return media_id, link


# ---------------------------------------------------------------- YouTube API

class YouTube:
    def __init__(self, auth):
        self.auth = auth

    def call(self, method, url, params=None, body=None, data=None, ctype=None, headers=None):
        if params:
            url += "?" + urllib.parse.urlencode(params)
        if body is not None:
            data, ctype = json.dumps(body).encode("utf-8"), "application/json; charset=UTF-8"
        for attempt in range(2):
            h = {"Authorization": "Bearer " + self.auth.access_token()}
            if ctype:
                h["Content-Type"] = ctype
            h.update(headers or {})
            req = urllib.request.Request(url, data=data, method=method, headers=h)
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    raw = r.read()
                    return r.headers, (json.loads(raw) if raw else None)
            except urllib.error.HTTPError as e:
                if e.code == 401 and attempt == 0:
                    self.auth.invalidate()
                    continue
                raise ApiError(e.code, e.read().decode("utf-8", "replace")) from None

    def _put(self, url, data, content_range):
        u = urllib.parse.urlsplit(url)
        cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
        conn = cls(u.netloc, timeout=300)
        try:
            conn.request("PUT", u.path + ("?" + u.query if u.query else ""), body=data, headers={
                "Authorization": "Bearer " + self.auth.access_token(),
                "Content-Length": str(len(data)), "Content-Range": content_range})
            r = conn.getresponse()
            return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read().decode("utf-8", "replace")
        finally:
            conn.close()

    def upload_video(self, path, metadata, notify, progress):
        """Resumable upload; survives network drops and 5xx by resuming from the server's offset."""
        size = os.path.getsize(path)
        headers, _ = self.call("POST", UPLOAD_API + "/videos", params={
            "uploadType": "resumable", "part": "snippet,status",
            "notifySubscribers": "true" if notify else "false"}, body=metadata,
            headers={"X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"})
        session = headers["Location"]
        offset, failures = 0, 0
        with open(path, "rb") as f:
            while True:
                try:
                    if failures:  # ask the server how much it has
                        status, h, body = self._put(session, b"", "bytes */%d" % size)
                    else:
                        f.seek(offset)
                        chunk = f.read(CHUNK)
                        status, h, body = self._put(
                            session, chunk, "bytes %d-%d/%d" % (offset, offset + len(chunk) - 1, size))
                except (OSError, http.client.HTTPException) as e:
                    status, h, body = None, {}, str(e)

                if status in (200, 201):
                    progress(size, size)
                    return json.loads(body)
                if status == 308:
                    rng = h.get("range")
                    offset = int(rng.rsplit("-", 1)[1]) + 1 if rng else 0
                    failures = 0
                    progress(offset, size)
                    continue
                if status is None or status in (401, 429) or status >= 500:
                    failures += 1
                    if failures > 8:
                        raise RuntimeError("Upload failed after retries: %s %s" % (status, body[:300]))
                    if status == 401:
                        self.auth.invalidate()
                    time.sleep(min(60, 2 ** failures))
                    continue
                raise ApiError(status, body)

    def update_metadata(self, video_id, metadata):
        """videos.update of snippet + status (title, description, tags, category, language, privacy...)."""
        body = {"id": video_id, "snippet": metadata["snippet"], "status": metadata["status"]}
        self.call("PUT", API + "/videos", params={"part": "snippet,status"}, body=body)

    def delete_video(self, video_id):
        """True when deleted or already gone (404)."""
        try:
            self.call("DELETE", API + "/videos", params={"id": video_id})
        except ApiError as e:
            if e.code != 404:
                raise
        return True

    def set_thumbnail(self, video_id, path):
        with open(path, "rb") as f:
            data = f.read()
        ctype = "image/png" if path.lower().endswith(".png") else "image/jpeg"
        self.call("POST", UPLOAD_API + "/thumbnails/set", params={"videoId": video_id}, data=data, ctype=ctype)

    def playlist_id(self, title, privacy):
        token = None
        while True:
            params = {"part": "snippet", "mine": "true", "maxResults": "50"}
            if token:
                params["pageToken"] = token
            _, r = self.call("GET", API + "/playlists", params=params)
            for item in r.get("items", []):
                if item["snippet"]["title"].strip().lower() == title.lower():
                    return item["id"]
            token = r.get("nextPageToken")
            if not token:
                break
        _, r = self.call("POST", API + "/playlists", params={"part": "snippet,status"},
                         body={"snippet": {"title": title}, "status": {"privacyStatus": privacy}})
        return r["id"]

    def add_to_playlist(self, playlist_id, video_id):
        self.call("POST", API + "/playlistItems", params={"part": "snippet"}, body={"snippet": {
            "playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": video_id}}})


def publish(job, progress, status, log=lambda text: None):
    """Posts to every platform turned on in the job that has no result yet, so Retry skips finished ones.
    progress(done, total, platform). Fills job["video_id"] / job["instagram_media_id"].
    Returns (links, warnings, errors); links = [(platform, url)]."""
    links, warnings, errors = [], [], []
    if job.get("youtube", True):
        if not job.get("video_id"):
            try:
                job["video_id"], w = publish_youtube(job, lambda d, t: progress(d, t, "YouTube"), status)
                warnings += ["YouTube: " + x for x in w]
                for x in w:  # warnings stay in <timeline>.job.log too (the window may be closed unread)
                    log("warning: YouTube: " + x)
            except Exception as e:
                log(traceback.format_exc())
                errors.append("YouTube: %s" % e)
        if job.get("video_id"):
            links.append(("YouTube", "https://youtu.be/" + job["video_id"]))
            record_status(job)
            w = delete_old_video(job, status)
            if w:
                warnings.append("YouTube: " + w)
                log("warning: YouTube: " + w)
    if job.get("instagram"):
        if not job.get("instagram_media_id"):
            try:
                job["instagram_media_id"], job["instagram_url"] = post_reel(
                    job, lambda d, t: progress(d, t, "Instagram"), status)
            except Exception as e:
                log(traceback.format_exc())
                errors.append("Instagram: %s" % e)
        if job.get("instagram_media_id"):
            links.append(("Instagram", job.get("instagram_url") or "https://www.instagram.com/"))
    return links, warnings, errors


def publication(job):
    """Where this upload went on YouTube."""
    return {"VideoId": job["video_id"], "Url": "https://youtu.be/" + job["video_id"],
            "ChannelId": job.get("channel", ""), "ChannelTitle": job.get("channel_title", ""),
            "PublishedAt": job.get("publish_at") or dt.datetime.now().isoformat(timespec="seconds"),
            "Title": job.get("title", "")}


def published_record(project, timeline, pipe=None):
    """The current YouTube video of this timeline (pipeline: Publish.json of the episode, language entry; else the project profile)."""
    if pipe:
        if not pipe.get("published_video_id"):
            return None
        return {"VideoId": pipe["published_video_id"], "Url": pipe.get("published_url", ""),
                "ChannelId": pipe.get("published_channel_id", ""), "ChannelTitle": pipe.get("published_channel_title", ""),
                "PublishedAt": pipe.get("published_at", ""), "ChannelStore": pipe.get("channel_store", "")}
    return load_profile(project).get("published", {}).get(timeline)


def record_status(job):
    """Remembers where the video was published (once): pipeline episode -> <episode folder>\\Publish.json, language
    entry (YouTubeVideoId, link, channel, date + the history in Publications), and the Published step in Status.json;
    other projects -> the project profile."""
    if job.get("status_recorded"):
        return
    pub, st = publication(job), job.get("pipeline_status")
    try:
        if st:
            ctx = pcore.context(st["project"], st["timeline"])
            history = pcore.read_publish(ctx, st["lang"]).get("Publications") or []
            pcore.update_publish(ctx, st["lang"], YouTubeVideoId=pub["VideoId"], YouTubeUrl=pub["Url"],
                                 YouTubeChannelId=pub["ChannelId"], YouTubeChannelTitle=pub["ChannelTitle"],
                                 PublishedAt=pub["PublishedAt"], Publications=history + [pub],
                                 ThumbnailSet=bool(job.get("thumbnail_set")), ThumbnailError=job.get("thumbnail_error") or "")
            pcore.mark_step(ctx, "Published", lang=st["lang"])
        elif job.get("origin"):
            prof = load_profile(job["origin"]["project"])
            prof.setdefault("published", {})[job["origin"]["timeline"]] = pub
            os.makedirs(PROFILES_DIR, exist_ok=True)
            with open(profile_path(job["origin"]["project"]), "w", encoding="utf-8") as f:
                json.dump(prof, f, ensure_ascii=False, indent=2)
        job["status_recorded"] = True
    except Exception:
        pcore.log_error("status")


def delete_old_video(job, status=lambda s: None):
    """After the new upload: deletes the previous video when the form was answered 'Yes, delete the old one'.
    Returns a warning text or ''."""
    old = job.get("delete_old")
    if not old or job.get("old_deleted") or old.get("VideoId") == job.get("video_id"):
        return ""
    status("YouTube: deleting the old video %s..." % old["VideoId"])
    try:
        YouTube(Auth(old.get("ChannelId") or job["channel"], store=old.get("ChannelStore") or job.get("channel_store"))
                ).delete_video(old["VideoId"])
    except Exception as e:
        return "The old video %s was not deleted (%s) - delete it in YouTube Studio." % (old["Url"], e)
    job["old_deleted"] = True
    st = job.get("pipeline_status")
    if st:
        try:
            ctx = pcore.context(st["project"], st["timeline"])
            history = pcore.read_publish(ctx, st["lang"]).get("Publications") or []
            for p in history:
                if p.get("VideoId") == old["VideoId"]:
                    p["DeletedAt"] = dt.datetime.now().isoformat(timespec="seconds")
            pcore.update_publish(ctx, st["lang"], Publications=history)
        except Exception:
            pcore.log_error("status delete")
    return ""


VERIFY_HINT = ("YouTube accepts custom covers only from a verified channel: verify it at https://www.youtube.com/verify, "
               "then run SmmPublisher again on this timeline and choose 'Set the cover only'.")


def custom_thumbnails_allowed(yt):
    """False when the channel is not verified (longUploadsStatus != allowed): thumbnails.set is refused then."""
    try:
        _, r = yt.call("GET", API + "/channels", params={"part": "status", "mine": "true"})
        return ((r.get("items") or [{}])[0].get("status") or {}).get("longUploadsStatus") == "allowed"
    except Exception:
        return True  # can't tell: try anyway


def set_cover(yt, vid, path, status=lambda s: None):
    """Sets the thumbnail (a just-uploaded video sometimes rejects it for a while); returns the error text or ''."""
    err = ""
    for attempt in range(4):
        status("YouTube: setting cover..." if not attempt else "YouTube: setting cover (try %d)..." % (attempt + 1))
        try:
            yt.set_thumbnail(vid, path)
            return ""
        except ApiError as e:
            err = str(e)
            if e.code == 403:  # not allowed for this channel: retrying won't help
                return err
        except Exception as e:
            err = str(e)
        if attempt < 3:
            time.sleep(20)
    return err


def publish_youtube(job, progress, status):
    """Upload + thumbnail + playlist. Returns (video_id, warnings)."""
    if not job.get("channel"):
        raise RuntimeError("No channel in the job - publish again and pick a channel.")
    yt = YouTube(Auth(job["channel"], store=job.get("channel_store")))
    status("YouTube: uploading video...")
    video = yt.upload_video(job["video"], build_metadata(job), job["notify"], progress)
    vid, warnings = video["id"], []
    if job.get("thumbnail"):
        err = set_cover(yt, vid, job["thumbnail"], status)
        job["thumbnail_set"], job["thumbnail_error"] = not err, err
        if err:
            warnings.append("Cover not set (%s). %s" % (err, VERIFY_HINT))
    else:
        job["thumbnail_set"], job["thumbnail_error"] = False, "no cover frame was extracted"
        warnings.append("No cover frame was extracted.")
    if job.get("playlist"):
        status("YouTube: adding to playlist...")
        try:
            privacy = "public" if job.get("publish_at") else job["privacy"]
            yt.add_to_playlist(yt.playlist_id(job["playlist"], privacy), vid)
        except Exception as e:
            warnings.append("Playlist not updated (%s)." % e)
    return vid, warnings


# ---------------------------------------------------------------- UI

def bring_to_front(root):
    root.attributes("-topmost", True)
    root.after(400, lambda: root.attributes("-topmost", False))
    root.focus_force()


# Tk binds Ctrl+V/C/X/A/Z to Latin keysyms only, so they die on the Russian layout.
# Map them by physical key (Windows virtual-key codes) and add a right-click menu.
EDIT_KEYS = {86: "<<Paste>>", 67: "<<Copy>>", 88: "<<Cut>>", 65: "<<SelectAll>>", 90: "<<Undo>>"}


def install_clipboard_support(root):
    import tkinter as tk
    from tkinter import ttk
    editable = (tk.Text, tk.Entry, ttk.Entry)

    def on_ctrl_key(event):
        if event.keysym.lower() in ("v", "c", "x", "a", "z"):
            return None  # Latin layout: Tk's own bindings already handle it
        action = EDIT_KEYS.get(event.keycode)
        if action and isinstance(event.widget, editable):
            event.widget.event_generate(action)
            return "break"
        return None

    def on_right_click(event):
        w = event.widget
        if not isinstance(w, editable):
            return
        w.focus_set()
        menu = tk.Menu(w, tearoff=0)
        for label, action in (("Cut", "<<Cut>>"), ("Copy", "<<Copy>>"), ("Paste", "<<Paste>>"),
                              (None, None), ("Select All", "<<SelectAll>>")):
            if label:
                menu.add_command(label=label, command=lambda a=action: w.event_generate(a))
            else:
                menu.add_separator()
        menu.tk_popup(event.x_root, event.y_root)

    root.bind_all("<Control-KeyPress>", on_ctrl_key)
    root.bind_all("<Button-3>", on_right_click)
    for cls in ("Text", "Entry", "TEntry"):
        root.bind_class(cls, "<Control-a>", lambda e: (e.widget.event_generate("<<SelectAll>>"), "break")[1])


def _try(fn):
    try:
        return {"info": fn()}
    except Exception as e:
        return {"error": str(e)}


def run_form(state_path, result_path):
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk

    if not os.path.isfile(CLIENT_FILE) and os.path.isfile(OLD_CLIENT_FILE):
        try:
            install_client_file(OLD_CLIENT_FILE)
        except Exception:
            pass
    with open(state_path, encoding="utf-8") as f:
        state = json.load(f)
    project = state["project"]
    values = dict(DEFAULTS, **load_profile(project))
    title = state.get("cover_title") or values.get("title") or state.get("timeline", "")
    pipe = state.get("pipeline")  # episode: texts of the timeline's language + its YouTube channel
    if pipe:
        title = pipe.get("title") or title
        values.update(description=pipe.get("description", ""), tags=pipe.get("tags", ""),
                      language=pipe.get("language", ""), youtube=True, instagram=False)
    published = published_record(project, state.get("timeline", ""), pipe)  # the video already on YouTube, if any
    source_refs = (pipe or {}).get("source_refs") or []  # timestamped source references of the Cutlist fragments

    root = tk.Tk()
    install_clipboard_support(root)
    refs_var = tk.BooleanVar(value=bool(pcore.plugin_config("SmmPublisher", {}).get("add_source_refs", True)))
    root.title("SmmPublisher - " + project + (" (%s)" % pipe["lang"] if pipe else ""))
    frm = ttk.Frame(root, padding=12)
    frm.grid(sticky="nsew")
    root.columnconfigure(0, weight=1)
    root.rowconfigure(0, weight=1)
    frm.columnconfigure(1, weight=1)

    def label(row, text):
        ttk.Label(frm, text=text).grid(row=row, column=0, sticky="nw", padx=(0, 8), pady=4)

    title_var = tk.StringVar(value=title)
    label(0, "Title")
    ttk.Entry(frm, textvariable=title_var, width=70).grid(row=0, column=1, sticky="ew", pady=4)
    counter = ttk.Label(frm, width=8)
    counter.grid(row=0, column=2, sticky="w", padx=4)
    title_var.trace_add("write", lambda *a: counter.config(text="%d/100" % len(title_var.get())))
    counter.config(text="%d/100" % len(title))

    label(1, "Description")
    desc = tk.Text(frm, width=70, height=12, wrap="word", undo=True)
    desc.grid(row=1, column=1, columnspan=2, sticky="nsew", pady=4)
    desc.insert("1.0", values["description"])
    frm.rowconfigure(1, weight=1)

    entries = {}
    for row, (key, text) in enumerate([("tags", "Tags (comma separated)"),
                                       ("playlist", "Playlist (created if missing)"),
                                       ("schedule", "Schedule (YYYY-MM-DD HH:MM)"),
                                       ("language", "Language")], start=2):
        label(row, text)
        entries[key] = tk.StringVar(value=values.get(key, ""))
        ttk.Entry(frm, textvariable=entries[key]).grid(row=row, column=1, columnspan=2, sticky="ew", pady=4)

    label(6, "Category")
    names = [n for n, _ in CATEGORIES]
    cat_var = tk.StringVar(value=next((n for n, c in CATEGORIES if c == values["category"]), names[0]))
    ttk.Combobox(frm, textvariable=cat_var, values=names, state="readonly").grid(row=6, column=1, sticky="w", pady=4)

    label(7, "Privacy")
    privacy_var = tk.StringVar(value=values["privacy"])
    ttk.Combobox(frm, textvariable=privacy_var, values=PRIVACY, state="readonly").grid(row=7, column=1, sticky="w", pady=4)

    checks = {}
    for row, (key, text) in enumerate([("notify", "Notify subscribers"),
                                       ("made_for_kids", "Made for kids"),
                                       ("synthetic", "Altered or synthetic content")], start=8):
        checks[key] = tk.BooleanVar(value=values[key])
        ttk.Checkbutton(frm, text=text, variable=checks[key]).grid(row=row, column=1, sticky="w")

    label(11, "Channel")
    chan_row = ttk.Frame(frm)
    chan_row.grid(row=11, column=1, columnspan=2, sticky="w", pady=4)
    chan_var = tk.StringVar()
    chan_box = ttk.Combobox(chan_row, textvariable=chan_var, state="readonly", width=55)
    chan_box.pack(side="left")
    channels = {}  # label -> channel id

    def refresh_channels(select=None):
        channels.clear()
        for c in list_channels():
            channels[channel_label(c)] = c["id"]
        chan_box["values"] = list(channels)
        want = select or values.get("channel")
        pick = next((lab for lab, cid in channels.items() if cid == want), None)
        if pick:
            chan_var.set(pick)
        elif len(channels) == 1:
            chan_var.set(next(iter(channels)))

    def add_channel():
        add_btn.state(["disabled"])
        status.config(text="Sign in in the browser and choose the channel...")
        res = {}

        def work():
            try:
                res["info"] = Auth().add_channel()
            except Exception as e:
                res["error"] = str(e)

        def wait_result():
            if not res:
                root.after(300, wait_result)
                return
            add_btn.state(["!disabled"])
            status.config(text="")
            if "error" in res:
                messagebox.showerror("YouTube sign-in", res["error"], parent=root)
            else:
                refresh_channels(res["info"]["id"])
                bring_to_front(root)

        threading.Thread(target=work, daemon=True).start()
        wait_result()

    def remove_channel():
        """Forgets the chosen channel: its sign-in is revoked at Google and its token file deleted."""
        cid = channels.get(chan_var.get())
        if not cid:
            return
        if not messagebox.askyesno("SmmPublisher", "Remove the channel '%s'?\n\nIts sign-in is revoked; to upload to it "
                                   "again, add it with 'Add channel...'." % chan_var.get(), parent=root):
            return
        forget_channel(channel_path(cid))
        chan_var.set("")
        refresh_channels()

    add_btn = ttk.Button(chan_row, text="Add channel...", command=add_channel)
    add_btn.pack(side="left", padx=(6, 0))
    remove_btn = ttk.Button(chan_row, text="Remove", command=remove_channel)
    remove_btn.pack(side="left", padx=(6, 0))
    refresh_channels()
    if pipe:  # the channel of this language from ChannelSettings; "Change channel..." / "Remove" manage it
        def pipe_channel_label():
            try:
                with open(pipe["channel_store"], encoding="utf-8") as f:
                    info = json.load(f)
                channels.clear()
                channels[channel_label(info) + "  [" + pipe["lang"] + "]"] = info["id"]
                chan_box["values"] = list(channels)
                chan_var.set(next(iter(channels)))
            except (OSError, ValueError, KeyError):
                channels.clear()
                chan_box["values"] = []
                chan_var.set("not signed in - click Change channel... (" + pipe["lang"] + ")")
            remove_btn.state(["!disabled"] if channels else ["disabled"])

        def pipe_sign_in():
            if channels and not messagebox.askyesno(
                    "SmmPublisher", "Replace the %s channel '%s'?\n\nThe browser opens: choose the Google account and the "
                    "channel to upload to. The current channel stays until the new sign-in succeeds."
                    % (pipe["lang"], chan_var.get()), parent=root):
                return
            add_btn.state(["disabled"])
            status.config(text="Sign in in the browser and choose the %s channel..." % pipe["lang"])
            res = {}
            threading.Thread(target=lambda: res.update(_try(lambda: Auth(store=pipe["channel_store"]).add_channel())),
                             daemon=True).start()

            def wait_result():
                if not res:
                    return root.after(300, wait_result)
                add_btn.state(["!disabled"])
                status.config(text="")
                if "error" in res:
                    messagebox.showerror("YouTube sign-in", res["error"], parent=root)
                pipe_channel_label()
                bring_to_front(root)
            wait_result()

        def pipe_remove():
            if not messagebox.askyesno(
                    "SmmPublisher", "Remove the %s channel '%s' from this channel's settings?\n\nIts sign-in is revoked; "
                    "connect the right one with 'Change channel...'." % (pipe["lang"], chan_var.get()), parent=root):
                return
            forget_channel(pipe["channel_store"])
            pipe_channel_label()

        chan_box.state(["disabled"])
        add_btn.config(text="Change channel...", command=pipe_sign_in)
        remove_btn.config(command=pipe_remove)
        pipe_channel_label()

    label(12, "Google OAuth file")
    oauth_row = ttk.Frame(frm)
    oauth_row.grid(row=12, column=1, columnspan=2, sticky="w", pady=4)
    oauth_state = ttk.Label(oauth_row)
    oauth_state.pack(side="left")

    def show_oauth():
        if os.path.isfile(CLIENT_FILE):
            oauth_state.config(text="loaded", foreground="green")
        else:
            oauth_state.config(text="not set - choose client_secret_....json from Google Cloud", foreground="red")

    def choose_oauth():
        path = filedialog.askopenfilename(
            parent=root, title="Google OAuth client file",
            initialdir=os.path.join(os.path.expanduser("~"), "Downloads"),
            filetypes=[("Google OAuth client", "client_secret*.json"), ("JSON", "*.json"), ("All files", "*.*")])
        if not path:
            return
        try:
            install_client_file(path)
        except Exception as e:
            messagebox.showerror("Google OAuth file", str(e), parent=root)
        show_oauth()

    ttk.Button(oauth_row, text="Choose file...", command=choose_oauth).pack(side="left", padx=(6, 0))
    show_oauth()

    label(13, "Instagram account")
    ig_row = ttk.Frame(frm)
    ig_row.grid(row=13, column=1, columnspan=2, sticky="w", pady=4)
    ig_var = tk.StringVar()
    ig_box = ttk.Combobox(ig_row, textvariable=ig_var, state="readonly", width=55)
    ig_box.pack(side="left")
    ig_accounts = {}  # label -> user id

    def refresh_ig(select=None):
        ig_accounts.clear()
        for a in list_ig_accounts():
            ig_accounts[ig_account_label(a)] = a["id"]
        ig_box["values"] = list(ig_accounts)
        want = select or values.get("instagram_account")
        pick = next((lab for lab, uid in ig_accounts.items() if uid == want), None)
        if pick:
            ig_var.set(pick)
        elif len(ig_accounts) == 1:
            ig_var.set(next(iter(ig_accounts)))

    def add_ig():
        token = simpledialog.askstring(
            "Instagram account",
            "Paste the access token of the Instagram account.\n\n"
            "Meta app > Use cases > Customize > API setup with Unified login >\n"
            "2. Generate access tokens > Generate token > Copy.", parent=root)
        if not token:
            return
        check_ig(token, "")

    def check_ig(token, ig_id):
        ig_btn.state(["disabled"])
        status.config(text="Checking the Instagram token...")
        res = {}

        def work():
            try:
                res["info"] = add_ig_account(token, ig_id)
            except NeedIgId:
                res["need_id"] = True
            except Exception as e:
                res["error"] = str(e)

        def wait_result():
            if not res:
                root.after(300, wait_result)
                return
            ig_btn.state(["!disabled"])
            status.config(text="")
            if "need_id" in res:
                ig_id = simpledialog.askstring(
                    "Instagram account",
                    "This is a Facebook-type token. Enter the Instagram account ID:\n"
                    "the number under the account name in '2. Generate access tokens'\n"
                    "on the Meta page (it starts with 1784...).", parent=root)
                if ig_id and ig_id.strip():
                    check_ig(token, ig_id)
            elif "error" in res:
                messagebox.showerror("Instagram account", res["error"], parent=root)
            else:
                refresh_ig(res["info"]["id"])
                bring_to_front(root)

        threading.Thread(target=work, daemon=True).start()
        wait_result()

    def sign_in_fb():
        if not meta_app_secret():
            secret = simpledialog.askstring(
                "Sign in with Facebook",
                "Paste the App secret of the Meta app (one time).\n\n"
                "Meta app > App settings > Basic > App secret > Show > copy.", parent=root, show="*")
            if not secret or not secret.strip():
                return
            save_meta_app_secret(secret)
        state = secrets.token_urlsafe(16)
        webbrowser.open(meta_login_url(state))
        pasted = simpledialog.askstring(
            "Sign in with Facebook",
            "Sign in in the browser and allow access to the Instagram account.\n"
            "The browser then opens example.com/smmpublisher?code=...\n\n"
            "Copy that whole address from the address bar and paste it here.", parent=root)
        if not pasted:
            return
        try:
            token = meta_token_from_redirect(pasted, state)
        except Exception as e:
            messagebox.showerror("Sign in with Facebook", str(e), parent=root)
            return
        check_ig(token, "")

    ig_btn = ttk.Button(ig_row, text="Add account...", command=add_ig)
    ig_btn.pack(side="left", padx=(6, 0))
    fb_btn = ttk.Button(ig_row, text="Sign in with Facebook...", command=sign_in_fb)
    fb_btn.pack(side="left", padx=(6, 0))
    refresh_ig()

    label(14, "Publish to")
    targets = ttk.Frame(frm)
    targets.grid(row=14, column=1, columnspan=2, sticky="w", pady=4)
    yt_on = tk.BooleanVar(value=values.get("youtube", True))
    ig_on = tk.BooleanVar(value=values.get("instagram", False))
    ttk.Checkbutton(targets, text="YouTube", variable=yt_on).pack(side="left")
    ig_check = ttk.Checkbutton(targets, text="Instagram Reels", variable=ig_on)
    ig_check.pack(side="left", padx=(12, 0))
    if pipe:  # the pipeline publishes to YouTube only
        ig_on.set(False)
        ig_check.pack_forget()
        for w in frm.grid_slaves(row=13):
            w.grid_remove()

    status = ttk.Label(frm, foreground="gray")
    status.grid(row=15, column=0, columnspan=3, sticky="w", pady=(8, 0))
    buttons = ttk.Frame(frm)
    buttons.grid(row=16, column=0, columnspan=3, sticky="e", pady=(8, 0))

    def set_cover_only(p, cover):
        """Sets the cover on the already published video of this language; no render, no upload."""
        status.config(text="YouTube: setting cover...")
        root.update()
        try:
            yt = YouTube(Auth(store=p["channel_store"]))
            if not custom_thumbnails_allowed(yt):
                raise RuntimeError("the channel is still not verified. " + VERIFY_HINT)
            err = set_cover(yt, p["published_video_id"], cover)
            if err:
                raise RuntimeError(err)
            ctx = pcore.context(p["project"], p["timeline"])
            pcore.update_publish(ctx, p["lang"], ThumbnailSet=True, ThumbnailError="")
        except Exception as e:
            status.config(text="")
            return messagebox.showerror("SmmPublisher", "Cover not set: %s" % e, parent=root)
        messagebox.showinfo("SmmPublisher", "Cover set:\n" + p["published_url"], parent=root)
        root.destroy()

    def collect():
        f = {k: v.get() for k, v in entries.items()}
        f.update({k: v.get() for k, v in checks.items()})
        f.update(title=title_var.get(), description=desc.get("1.0", "end-1c"),
                 category=dict(CATEGORIES)[cat_var.get()], privacy=privacy_var.get(),
                 channel=channels.get(chan_var.get(), ""), youtube=yt_on.get(), instagram=ig_on.get(),
                 instagram_account=ig_accounts.get(ig_var.get(), ""))
        return f

    def on_publish():
        fields = collect()
        try:
            job = add_source_refs(validate(fields))
            if job["youtube"] and not fields["channel"]:
                raise ValueError("Choose a YouTube channel (Add channel... signs in to a new one).")
            if job["instagram"] and not fields["instagram_account"]:
                raise ValueError("Choose an Instagram account (Add account... adds one).")
        except ValueError as e:
            messagebox.showerror("SmmPublisher", str(e), parent=root)
            return
        if state.get("has_cover") is False and not messagebox.askyesno(
                "SmmPublisher", "The cover is not created: there is no clip on the 'Cover' track at the first frame "
                "of this timeline (make it with YoutubeCover).\n\nWithout it the first frame of the video becomes "
                "the YouTube cover.\n\nYes - publish without the cover\nNo - cancel", icon="warning", parent=root):
            return
        if pipe and pipe.get("published_url"):
            cover = pipe.get("cover_file") or ""
            if pipe.get("published_video_id") and not pipe.get("thumbnail_set") and os.path.isfile(cover):
                choice = messagebox.askyesnocancel(
                    "SmmPublisher", "This language (%s) is already published, but its cover was not set:\n%s\n\n"
                    "Yes - set the cover only (on the published video)\nNo - publish the video again\nCancel - nothing"
                    % (pipe["lang"], pipe["published_url"]), parent=root)
                if choice is None:
                    return
                if choice:
                    return set_cover_only(pipe, cover)
        delete_old = None
        if published and job["youtube"]:  # published before: ask what happens to that video
            choice = messagebox.askyesnocancel(
                "SmmPublisher", "This timeline is already published on YouTube:\n%s\n(%s, %s)\n\n"
                "Delete the old video?\n\nYes - publish the new one, then delete the old one\n"
                "No - publish the new one and keep the old one\nCancel - publish nothing\n\n"
                "To change only the title, description or tags use 'Update info only'."
                % (published.get("Url"), published.get("ChannelTitle") or published.get("ChannelId") or "?",
                   published.get("PublishedAt") or "?"), parent=root)
            if choice is None:
                return
            if choice:
                delete_old = dict(published)
        job.update(channel=fields["channel"], channel_title=chan_var.get(),
                   instagram_account=fields["instagram_account"], instagram_username=ig_var.get(),
                   origin={"project": project, "timeline": state.get("timeline", "")})
        if delete_old:
            job["delete_old"] = delete_old
        if pipe:
            job.update(channel_store=pipe["channel_store"], instagram=False, pipeline_status={
                "project": pipe["project"], "timeline": pipe["timeline"], "lang": pipe["lang"]})
        publish_btn.state(["disabled"])
        checks_to_run = []
        if job["youtube"]:
            checks_to_run.append(("YouTube sign-in", "Checking YouTube sign-in (finish it in the browser if it opens)...",
                                  lambda: Auth(fields["channel"], store=job.get("channel_store")).access_token()))
        if job["instagram"]:
            checks_to_run.append(("Instagram account", "Checking the Instagram account...",
                                  lambda: IgAccount(fields["instagram_account"]).check()))
        for title_text, text, check in checks_to_run:
            status.config(text=text)
            root.update()
            try:
                check()
            except Exception as e:
                status.config(text="")
                publish_btn.state(["!disabled"])
                messagebox.showerror(title_text, str(e), parent=root)
                return
        if job["youtube"]:
            status.config(text="Checking whether the channel may use custom covers...")
            root.update()
            allowed = custom_thumbnails_allowed(YouTube(Auth(fields["channel"], store=job.get("channel_store"))))
            status.config(text="")
            if not allowed and not messagebox.askyesno(
                    "SmmPublisher", "This YouTube channel is not verified, so YouTube will refuse the cover "
                    "(the first frame with the title) and pick a frame itself.\n\n" + VERIFY_HINT +
                    "\n\nPublish anyway?", parent=root):
                publish_btn.state(["!disabled"])
                return
        save_texts(fields)  # episode: back into SourceOrEpisodeSettings; other projects: the profile
        with open(result_path, "w", encoding="utf-8") as f:
            json.dump(job, f, ensure_ascii=False, indent=2)
        root.destroy()

    def save_texts(fields):
        """Episode: the edited title / description / tags go back to SourceOrEpisodeSettings of the language."""
        if not pipe:
            return save_profile(project, fields)
        try:
            ctx = pcore.context(pipe["project"], pipe["timeline"])
            level = pcore.item_file(ctx["folder"])
            for key, value in (("Title", fields["title"]), ("Description", fields["description"]), ("Tags", fields["tags"])):
                pcore.save_override(ctx, level, [key + pipe["lang"]], value.strip())
        except Exception:
            pcore.log_error("save texts")

    def add_source_refs(job):
        """Ticked 'Add timestamped source reference': the Cutlist fragments' sources (YouTube link with ?t= and the
        visible time span, or course + file + time span) go to the end of the description. They are not saved into
        the episode's texts, so they are never doubled."""
        try:
            cfg = pcore.plugin_config("SmmPublisher", {})
            cfg["add_source_refs"] = bool(refs_var.get())
            pcore.save_plugin_config("SmmPublisher", cfg)
        except Exception:
            pass
        if not refs_var.get():
            return job
        new = [r for r in source_refs if r not in job["description"]]
        if new:
            job["description"] = (job["description"].rstrip() + "\n\n" if job["description"].strip() else "") + "\n".join(new)
            if len(job["description"].encode("utf-8")) > 5000:
                raise ValueError("Description with the source references is longer than 5000 bytes - "
                                 "shorten it or untick 'Add timestamped source reference'.")
        return job

    def on_update_info():
        """Only the metadata of the published video (title, description, tags, category, language, privacy...):
        no render, no upload."""
        fields = collect()
        try:
            job = add_source_refs(validate(fields))
        except ValueError as e:
            return messagebox.showerror("SmmPublisher", str(e), parent=root)
        update_btn.state(["disabled"])
        status.config(text="YouTube: updating the video info...")
        root.update()
        try:
            yt = YouTube(Auth(published.get("ChannelId") or fields["channel"] or None,
                              store=published.get("ChannelStore") or (pipe or {}).get("channel_store")))
            yt.update_metadata(published["VideoId"], build_metadata(job))
        except Exception as e:
            update_btn.state(["!disabled"])
            status.config(text="")
            return messagebox.showerror("SmmPublisher", "The video info was not updated: %s" % e, parent=root)
        save_texts(fields)
        if pipe:
            pcore.update_publish(pcore.context(pipe["project"], pipe["timeline"]), pipe["lang"],
                                 MetadataUpdatedAt=dt.datetime.now().isoformat(timespec="seconds"))
        messagebox.showinfo("SmmPublisher", "Video info updated:\n" + published.get("Url", ""), parent=root)
        root.destroy()  # no result file -> nothing is rendered

    ttk.Button(buttons, text="Cancel", command=root.destroy).pack(side="right", padx=(6, 0))
    publish_btn = ttk.Button(buttons, text="Render & Publish", command=on_publish)
    publish_btn.pack(side="right")
    if source_refs:  # episode with Cutlist fragments
        ttk.Checkbutton(buttons, text="Add timestamped source reference (%d)" % len(source_refs),
                        variable=refs_var).pack(side="left", padx=(0, 12))
    update_btn = ttk.Button(buttons, text="Update info only", command=on_update_info)
    if published:  # only for a timeline that is already on YouTube
        update_btn.pack(side="right", padx=(0, 6))
        ttk.Label(buttons, text="Published: " + published.get("Url", ""), foreground="gray").pack(side="left", padx=(0, 12))
    root.bind("<Escape>", lambda e: root.destroy())
    bring_to_front(root)
    root.mainloop()


def run_upload(job_path):
    import tkinter as tk
    from tkinter import ttk

    with open(job_path, encoding="utf-8") as f:
        job = json.load(f)
    log_path = os.path.splitext(job_path)[0] + ".log"
    events = queue.Queue()

    root = tk.Tk()
    install_clipboard_support(root)
    root.title("SmmPublisher - uploading")
    frm = ttk.Frame(root, padding=12)
    frm.pack(fill="both", expand=True)
    ttk.Label(frm, text=job["title"], font=("Segoe UI", 10, "bold"), wraplength=460).pack(anchor="w")
    if job.get("youtube", True) and job.get("channel_title"):
        ttk.Label(frm, text="YouTube: " + job["channel_title"], foreground="gray").pack(anchor="w")
    if job.get("instagram") and job.get("instagram_username"):
        ttk.Label(frm, text="Instagram: " + job["instagram_username"], foreground="gray").pack(anchor="w")
    bar = ttk.Progressbar(frm, length=460, maximum=1000)
    bar.pack(fill="x", pady=8)
    status = ttk.Label(frm, text="Starting...", wraplength=460, justify="left")
    status.pack(anchor="w")
    buttons = ttk.Frame(frm)
    buttons.pack(anchor="e", pady=(10, 0))
    started = [time.time(), None]  # upload start time, platform being uploaded

    def write_log(text):
        with open(log_path, "a", encoding="utf-8") as log:
            log.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")

    def save_job():
        with open(job_path, "w", encoding="utf-8") as f:
            json.dump(job, f, ensure_ascii=False, indent=2)

    def start():
        started[0], started[1] = time.time(), None
        bar.config(value=0)

        def worker():
            try:
                links, warnings, errors = publish(job, lambda d, t, p: events.put(("progress", d, t, p)),
                                                  lambda s: events.put(("status", s)), write_log)
                save_job()
                events.put(("done", links, warnings, errors))
            except Exception as e:
                write_log(traceback.format_exc())
                events.put(("error", str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def retry():
        for w in buttons.winfo_children():
            w.destroy()
        status.config(text="Retrying...")
        start()

    def button(text, cmd):
        ttk.Button(buttons, text=text, command=cmd).pack(side="left", padx=(6, 0))

    def poll():
        try:
            while True:
                ev = events.get_nowait()
                if ev[0] == "status":
                    status.config(text=ev[1])
                elif ev[0] == "progress":
                    done, total, platform = ev[1], ev[2], ev[3]
                    if started[1] != platform:
                        started[0], started[1] = time.time(), platform
                    bar.config(value=1000 * done / max(total, 1))
                    speed = done / max(time.time() - started[0], 1)
                    eta = (total - done) / speed if speed else 0
                    status.config(text="%s: uploading %d / %d MB  (%d%%, %d min left)" % (
                        platform, done >> 20, total >> 20, 100 * done // max(total, 1), eta // 60 + 1))
                elif ev[0] == "done":
                    links, warnings, errors = ev[1], ev[2], ev[3]
                    lines = []
                    if links:
                        root.clipboard_clear()
                        root.clipboard_append("\n".join(url for _, url in links))
                        when = " (scheduled %s UTC)" % job["publish_at"] if job.get("publish_at") else ""
                        lines += ["%s%s: %s" % (p, when if p == "YouTube" else "", url) for p, url in links]
                        lines.append("Link%s copied." % ("s" if len(links) > 1 else ""))
                    lines += warnings
                    if errors:
                        lines += ["Error - " + e for e in errors] + ["Log: " + log_path]
                    status.config(text="\n".join(lines))
                    root.title("SmmPublisher - " + ("failed" if errors and not links else
                                                    "partly done" if errors else "done"))
                    for w in buttons.winfo_children():
                        w.destroy()
                    for p, url in links:
                        if p == "YouTube":
                            vid = job["video_id"]
                            button("Open in Studio", lambda vid=vid: webbrowser.open(
                                "https://studio.youtube.com/video/%s/edit" % vid))
                            button("Open video", lambda url=url: webbrowser.open(url))
                        else:
                            button("Open Reel", lambda url=url: webbrowser.open(url))
                    if errors:
                        button("Retry", retry)
                    button("Close", root.destroy)
                    bring_to_front(root)
                elif ev[0] == "error":
                    status.config(text="Error: %s\nLog: %s" % (ev[1], log_path))
                    for w in buttons.winfo_children():
                        w.destroy()
                    button("Retry", retry)
                    button("Close", root.destroy)
                    bring_to_front(root)
        except queue.Empty:
            pass
        root.after(200, poll)

    start()
    poll()
    root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "form":
        run_form(sys.argv[2], sys.argv[3])
    elif len(sys.argv) >= 3 and sys.argv[1] == "upload":
        run_upload(sys.argv[2])
    else:
        print(__doc__)
        sys.exit(2)
