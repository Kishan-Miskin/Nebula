from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
import os, uuid, datetime, sqlite3

app = Flask(__name__)
CORS(app)

UPLOAD_FOLDER = "/app/uploads"
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

DB = "/app/data/posts.db"
os.makedirs("/app/data", exist_ok=True)

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp", "mp4", "mov", "webm"}

def get_db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                display_name TEXT,
                bio TEXT DEFAULT '',
                avatar TEXT,
                location TEXT DEFAULT '',
                website TEXT DEFAULT '',
                created_at TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS posts (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                text TEXT,
                media_url TEXT,
                media_kind TEXT,
                created_at TEXT,
                likes INTEGER DEFAULT 0,
                FOREIGN KEY (user_id) REFERENCES users(id)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS likes (
                user_id TEXT,
                post_id TEXT,
                PRIMARY KEY (user_id, post_id)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS followers (
                follower_id TEXT,
                following_id TEXT,
                PRIMARY KEY (follower_id, following_id)
            )
        """)
        conn.commit()

init_db()

def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS

def file_type(filename):
    ext = filename.rsplit(".", 1)[1].lower()
    return "video" if ext in {"mp4", "mov", "webm"} else "image"

def row_to_dict(row):
    return dict(row) if row else None

def enrich_post(post, current_user_id=None):
    p = dict(post)
    with get_db() as conn:
        user = conn.execute("SELECT * FROM users WHERE id = ?", (p["user_id"],)).fetchone()
        p["username"] = user["username"] if user else "unknown"
        p["display_name"] = user["display_name"] if user else "Unknown"
        p["avatar"] = user["avatar"] if user else ""
        if current_user_id:
            liked = conn.execute(
                "SELECT 1 FROM likes WHERE user_id=? AND post_id=?",
                (current_user_id, p["id"])
            ).fetchone()
            p["liked_by_me"] = bool(liked)
        else:
            p["liked_by_me"] = False
    return p

@app.route("/api/users/register", methods=["POST"])
def register():
    data = request.json
    username = data.get("username", "").strip().lower()
    display_name = data.get("display_name", username).strip()
    if not username:
        return jsonify({"error": "Username is required"}), 400
    user_id = uuid.uuid4().hex
    avatar = f"https://api.dicebear.com/7.x/thumbs/svg?seed={username}"
    created_at = datetime.datetime.utcnow().isoformat()
    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO users (id, username, display_name, bio, avatar, location, website, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (user_id, username, display_name, "", avatar, "", "", created_at)
            )
            conn.commit()
        return jsonify({"id": user_id, "username": username, "display_name": display_name, "avatar": avatar}), 201
    except sqlite3.IntegrityError:
        return jsonify({"error": "Username already taken"}), 409

@app.route("/api/users/login", methods=["POST"])
def login():
    data = request.json
    username = data.get("username", "").strip().lower()
    with get_db() as conn:
        user = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    if not user:
        return jsonify({"error": "User not found"}), 404
    return jsonify(row_to_dict(user))

@app.route("/api/users/<username>", methods=["GET"])
def get_profile(username):
    with get_db() as conn:
        user = conn.execute("SELECT * FROM users WHERE username=?", (username.lower(),)).fetchone()
        if not user:
            return jsonify({"error": "User not found"}), 404
        u = row_to_dict(user)
        u["followers_count"] = conn.execute(
            "SELECT COUNT(*) FROM followers WHERE following_id=?", (u["id"],)
        ).fetchone()[0]
        u["following_count"] = conn.execute(
            "SELECT COUNT(*) FROM followers WHERE follower_id=?", (u["id"],)
        ).fetchone()[0]
        u["posts_count"] = conn.execute(
            "SELECT COUNT(*) FROM posts WHERE user_id=?", (u["id"],)
        ).fetchone()[0]
    return jsonify(u)

@app.route("/api/users/<username>/edit", methods=["PUT"])
def edit_profile(username):
    data = request.json
    with get_db() as conn:
        user = conn.execute("SELECT * FROM users WHERE username=?", (username.lower(),)).fetchone()
        if not user:
            return jsonify({"error": "User not found"}), 404
        conn.execute("""
            UPDATE users SET display_name=?, bio=?, location=?, website=?
            WHERE username=?
        """, (
            data.get("display_name", user["display_name"]),
            data.get("bio", user["bio"]),
            data.get("location", user["location"]),
            data.get("website", user["website"]),
            username.lower()
        ))
        conn.commit()
        updated = conn.execute("SELECT * FROM users WHERE username=?", (username.lower(),)).fetchone()
    return jsonify(row_to_dict(updated))

@app.route("/api/users/<username>/follow", methods=["POST"])
def follow(username):
    follower_id = request.json.get("follower_id")
    with get_db() as conn:
        target = conn.execute("SELECT id FROM users WHERE username=?", (username.lower(),)).fetchone()
        if not target:
            return jsonify({"error": "User not found"}), 404
        try:
            conn.execute("INSERT INTO followers VALUES (?,?)", (follower_id, target["id"]))
            conn.commit()
            return jsonify({"status": "followed"})
        except sqlite3.IntegrityError:
            conn.execute("DELETE FROM followers WHERE follower_id=? AND following_id=?", (follower_id, target["id"]))
            conn.commit()
            return jsonify({"status": "unfollowed"})

@app.route("/api/posts", methods=["GET"])
def get_posts():
    current_user_id = request.args.get("user_id")
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM posts ORDER BY created_at DESC").fetchall()
    return jsonify([enrich_post(r, current_user_id) for r in rows])

@app.route("/api/posts", methods=["POST"])
def create_post():
    text = request.form.get("text", "").strip()
    user_id = request.form.get("user_id")
    if not user_id:
        return jsonify({"error": "Must be logged in to post"}), 401
    if not text and "media" not in request.files:
        return jsonify({"error": "Post must have text or media"}), 400
    media_url = None
    media_kind = None
    if "media" in request.files:
        file = request.files["media"]
        if file and allowed_file(file.filename):
            ext = file.filename.rsplit(".", 1)[1].lower()
            filename = f"{uuid.uuid4().hex}.{ext}"
            file.save(os.path.join(UPLOAD_FOLDER, filename))
            media_url = f"/uploads/{filename}"
            media_kind = file_type(file.filename)
        else:
            return jsonify({"error": "File type not allowed"}), 400
    post_id = uuid.uuid4().hex
    created_at = datetime.datetime.utcnow().isoformat()
    with get_db() as conn:
        conn.execute(
            "INSERT INTO posts (id, user_id, text, media_url, media_kind, created_at, likes) VALUES (?,?,?,?,?,?,0)",
            (post_id, user_id, text, media_url, media_kind, created_at)
        )
        conn.commit()
        post = conn.execute("SELECT * FROM posts WHERE id=?", (post_id,)).fetchone()
    return jsonify(enrich_post(post, user_id)), 201

@app.route("/api/posts/<post_id>/like", methods=["POST"])
def like_post(post_id):
    user_id = request.json.get("user_id")
    with get_db() as conn:
        try:
            conn.execute("INSERT INTO likes VALUES (?,?)", (user_id, post_id))
            conn.execute("UPDATE posts SET likes = likes + 1 WHERE id=?", (post_id,))
            conn.commit()
            likes = conn.execute("SELECT likes FROM posts WHERE id=?", (post_id,)).fetchone()[0]
            return jsonify({"likes": likes, "liked": True})
        except sqlite3.IntegrityError:
            conn.execute("DELETE FROM likes WHERE user_id=? AND post_id=?", (user_id, post_id))
            conn.execute("UPDATE posts SET likes = likes - 1 WHERE id=?", (post_id,))
            conn.commit()
            likes = conn.execute("SELECT likes FROM posts WHERE id=?", (post_id,)).fetchone()[0]
            return jsonify({"likes": likes, "liked": False})

@app.route("/api/posts/<post_id>", methods=["DELETE"])
def delete_post(post_id):
    data = request.json
    user_id = data.get("user_id")
    with get_db() as conn:
        post = conn.execute("SELECT * FROM posts WHERE id=?", (post_id,)).fetchone()
        if not post:
            return jsonify({"error": "Post not found"}), 404
        if post["user_id"] != user_id:
            return jsonify({"error": "Unauthorized"}), 403
        conn.execute("DELETE FROM posts WHERE id=?", (post_id,))
        conn.execute("DELETE FROM likes WHERE post_id=?", (post_id,))
        conn.commit()
    return jsonify({"status": "deleted"})

@app.route("/api/users/<username>/posts", methods=["GET"])
def get_user_posts(username):
    current_user_id = request.args.get("user_id")
    with get_db() as conn:
        user = conn.execute("SELECT * FROM users WHERE username=?", (username.lower(),)).fetchone()
        if not user:
            return jsonify({"error": "User not found"}), 404
        rows = conn.execute(
            "SELECT * FROM posts WHERE user_id=? ORDER BY created_at DESC", (user["id"],)
        ).fetchall()
    return jsonify([enrich_post(r, current_user_id) for r in rows])

@app.route("/api/users/<username>/liked", methods=["GET"])
def get_liked_posts(username):
    current_user_id = request.args.get("user_id")
    with get_db() as conn:
        user = conn.execute("SELECT * FROM users WHERE username=?", (username.lower(),)).fetchone()
        if not user:
            return jsonify({"error": "User not found"}), 404
        rows = conn.execute("""
            SELECT p.* FROM posts p
            JOIN likes l ON p.id = l.post_id
            WHERE l.user_id = ?
            ORDER BY p.created_at DESC
        """, (user["id"],)).fetchall()
    return jsonify([enrich_post(r, current_user_id) for r in rows])

@app.route("/uploads/<filename>")
def uploaded_file(filename):
    return send_from_directory(UPLOAD_FOLDER, filename)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=3000, debug=True)
