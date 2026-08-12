import base64
import json
import pickle
import random
import sqlite3
from datetime import datetime
from pathlib import Path

import cv2
import face_recognition
import numpy as np
from flask import Flask, flash, redirect, render_template, request, session, url_for
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "users.db"
MATCH_TOLERANCE = 0.5
LIVENESS_CHALLENGES = ("blink", "nod")
LIVENESS_PROMPTS = {
    "blink": "Liveness check: Blink naturally once.",
    "nod": "Liveness check: Rock your head up and down once.",
}

app = Flask(__name__)
app.config["SECRET_KEY"] = "replace-with-a-secure-secret-key"
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 * 1024
app.config["MAX_FORM_MEMORY_SIZE"] = 4 * 1024 * 1024

def init_db() -> None:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            image_path TEXT NOT NULL,
            face_encoding BLOB NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )

    cursor.execute("PRAGMA table_info(users)")
    existing_columns = {row[1] for row in cursor.fetchall()}

    if "password" not in existing_columns:
        cursor.execute("ALTER TABLE users ADD COLUMN password TEXT NOT NULL DEFAULT ''")

    conn.commit()
    conn.close()


def decode_image_payload(image_payload: str | None):
    if not image_payload:
        return None, "Please capture an image from the camera."

    if "," in image_payload:
        image_payload = image_payload.split(",", 1)[1]

    try:
        return base64.b64decode(image_payload), None
    except (ValueError, TypeError):
        return None, "Captured image data is invalid."


def get_face_encoding_from_bytes(file_bytes: bytes):
    nparr = np.frombuffer(file_bytes, np.uint8)
    img_bgr = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

    if img_bgr is None:
        return None, "Could not read image. Capture a valid camera frame."

    img_rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
    encodings = face_recognition.face_encodings(img_rgb)

    if len(encodings) == 0:
        return None, "No face found in the image."

    if len(encodings) > 1:
        return None, "Multiple faces detected. Upload an image with exactly one face."

    return encodings[0], None


def decode_liveness_frame_payloads(payload: str | None):
    if not payload:
        return None, "Liveness frames are missing."

    try:
        frame_payloads = json.loads(payload)
    except json.JSONDecodeError:
        return None, "Liveness frame payload is invalid."

    if not isinstance(frame_payloads, list) or len(frame_payloads) < 5:
        return None, "Not enough liveness frames captured. Please try again."

    if len(frame_payloads) > 20:
        return None, "Too many liveness frames were sent."

    frame_bytes_list = []
    for frame_payload in frame_payloads:
        if not isinstance(frame_payload, str):
            return None, "Liveness frame payload is invalid."

        frame_bytes, frame_error = decode_image_payload(frame_payload)
        if frame_error:
            return None, frame_error

        frame_bytes_list.append(frame_bytes)

    return frame_bytes_list, None


def _eye_aspect_ratio(eye_points: list[tuple[int, int]]) -> float:
    if len(eye_points) < 6:
        return 0.0

    p = np.array(eye_points[:6], dtype=np.float32)
    vertical_1 = np.linalg.norm(p[1] - p[5])
    vertical_2 = np.linalg.norm(p[2] - p[4])
    horizontal = np.linalg.norm(p[0] - p[3])

    if horizontal <= 1e-6:
        return 0.0

    return float((vertical_1 + vertical_2) / (2.0 * horizontal))


def _extract_liveness_metrics_from_bytes(file_bytes: bytes):
    nparr = np.frombuffer(file_bytes, np.uint8)
    img_bgr = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

    if img_bgr is None:
        return None

    img_rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
    all_landmarks = face_recognition.face_landmarks(img_rgb)

    if len(all_landmarks) != 1:
        return None

    lm = all_landmarks[0]

    left_eye = lm.get("left_eye")
    right_eye = lm.get("right_eye")
    nose_tip = lm.get("nose_tip")

    if not left_eye or not right_eye or not nose_tip:
        return None

    left_center = np.mean(np.array(left_eye, dtype=np.float32), axis=0)
    right_center = np.mean(np.array(right_eye, dtype=np.float32), axis=0)
    eye_mid_y = float((left_center[1] + right_center[1]) / 2.0)
    inter_eye = float(np.linalg.norm(right_center - left_center))
    if inter_eye <= 1e-6:
        return None

    nose_center = np.mean(np.array(nose_tip, dtype=np.float32), axis=0)
    nod_shift = float((nose_center[1] - eye_mid_y) / inter_eye)
    ear = (_eye_aspect_ratio(left_eye) + _eye_aspect_ratio(right_eye)) / 2.0

    return {
        "ear": ear,
        "nod": nod_shift,
    }


def verify_liveness_challenge(frame_bytes_list: list[bytes], challenge_key: str):
    metrics = []
    for frame_bytes in frame_bytes_list:
        frame_metrics = _extract_liveness_metrics_from_bytes(frame_bytes)
        if frame_metrics is not None:
            metrics.append(frame_metrics)

    if len(metrics) < 4:
        return False, "Could not verify liveness. Keep your full face visible and try again."

    ears = [m["ear"] for m in metrics]
    nods = [m["nod"] for m in metrics]

    if challenge_key == "blink":
        ear_drop = max(ears) - min(ears)
        if min(ears) <= 0.20 and ear_drop >= 0.05:
            return True, None
        return False, "Liveness check failed. Please blink clearly once and try again."

    if challenge_key == "nod":
        nod_span = max(nods) - min(nods)
        if nod_span >= 0.11:
            return True, None
        return False, "Liveness check failed. Please rock your head up and down once and try again."

    return False, "Invalid liveness challenge. Please refresh and try again."


def create_user(username: str, password: str, encoding: np.ndarray) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    try:
        password_hash = generate_password_hash(password)
        cursor.execute(
            """
            INSERT INTO users (username, password, image_path, face_encoding, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                username,
                password_hash,
                "camera-stream",
                pickle.dumps(encoding),
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()


def get_user_encoding(username: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT face_encoding FROM users WHERE username = ?", (username,))
    row = cursor.fetchone()
    conn.close()

    if not row:
        return None

    return pickle.loads(row[0])


def verify_user_password(username: str, password: str) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT password FROM users WHERE username = ?", (username,))
    row = cursor.fetchone()
    conn.close()

    if not row:
        return False

    return check_password_hash(row[0], password)


def update_user_password(username: str, new_password: str) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    try:
        password_hash = generate_password_hash(new_password)
        cursor.execute("UPDATE users SET password = ? WHERE username = ?", (password_hash, username))
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def update_user_face_profile(username: str, encoding: np.ndarray) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    try:
        cursor.execute(
            "UPDATE users SET face_encoding = ? WHERE username = ?",
            (pickle.dumps(encoding), username),
        )
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def register_user_flow(endpoint_name: str):
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "").strip()
    image_payload = request.form.get("face_image_data", "").strip()

    if not username:
        flash("Username is required.", "danger")
        return redirect(url_for(endpoint_name))

    if not password or len(password) < 6:
        flash("Password must be at least 6 characters.", "danger")
        return redirect(url_for(endpoint_name))

    file_bytes, error = decode_image_payload(image_payload)
    if error:
        flash(error, "danger")
        return redirect(url_for(endpoint_name))

    encoding, error = get_face_encoding_from_bytes(file_bytes)
    if error:
        flash(error, "danger")
        return redirect(url_for(endpoint_name))

    if create_user(username, password, encoding):
        flash("Registration successful! You can now log in.", "success")
        return redirect(url_for("login"))

    flash("Username already exists. Use a different username.", "warning")
    return redirect(url_for(endpoint_name))


init_db()


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        return register_user_flow(endpoint_name="register")

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()
        image_payload = request.form.get("face_image_data", "").strip()
        liveness_frames_payload = request.form.get("liveness_frames", "").strip()
        client_challenge = request.form.get("liveness_challenge", "").strip()
        expected_challenge = session.get("liveness_challenge")

        if not username:
            flash("Username is required.", "danger")
            return redirect(url_for("login"))

        if not password:
            flash("Password is required.", "danger")
            return redirect(url_for("login"))

        if not verify_user_password(username, password):
            flash("Invalid username or password.", "danger")
            return redirect(url_for("login"))

        file_bytes, error = decode_image_payload(image_payload)
        if error:
            flash(error, "danger")
            return redirect(url_for("login"))

        if expected_challenge not in LIVENESS_CHALLENGES or client_challenge != expected_challenge:
            flash("Liveness challenge expired. Please try login again.", "warning")
            return redirect(url_for("login"))

        liveness_frame_bytes, liveness_error = decode_liveness_frame_payloads(liveness_frames_payload)
        if liveness_error:
            flash(liveness_error, "danger")
            return redirect(url_for("login"))

        is_live, liveness_failure_message = verify_liveness_challenge(liveness_frame_bytes, expected_challenge)
        if not is_live:
            flash(liveness_failure_message, "danger")
            return redirect(url_for("login"))

        stored_encoding = get_user_encoding(username)
        if stored_encoding is None:
            flash("User not found.", "danger")
            return redirect(url_for("login"))

        login_encoding, error = get_face_encoding_from_bytes(file_bytes)
        if error:
            flash(error, "danger")
            return redirect(url_for("login"))

        distance = face_recognition.face_distance([stored_encoding], login_encoding)[0]
        is_face_match = bool(distance <= MATCH_TOLERANCE)
        is_match = bool(is_face_match)

        if is_match:
            flash(f"Login successful for {username}.", "success")
            session["authenticated_user"] = username
            session.pop("liveness_challenge", None)
            session["login_summary"] = {
                "is_face_match": is_face_match,
                "distance": f"{distance:.4f}",
                "logged_in_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            return redirect(url_for("dashboard"))
        else:
            if not is_face_match:
                flash("Access denied. Face does not match.", "danger")
            return redirect(url_for("login"))

    challenge_key = random.choice(LIVENESS_CHALLENGES)
    session["liveness_challenge"] = challenge_key
    return render_template("login.html", liveness_prompt=LIVENESS_PROMPTS[challenge_key], liveness_challenge=challenge_key)


@app.route("/dashboard", methods=["GET", "POST"])
def dashboard():
    username = session.get("authenticated_user")
    if not username:
        flash("Please log in first to access your dashboard.", "warning")
        return redirect(url_for("login"))

    if request.method == "POST":
        form_action = request.form.get("form_action", "change_password").strip()

        if form_action == "change_face_profile":
            face_password = request.form.get("face_password", "").strip()
            image_payload = request.form.get("face_image_data", "").strip()

            if not face_password:
                flash("Enter current passcode to update face profile.", "danger")
                return redirect(url_for("dashboard"))

            if not verify_user_password(username, face_password):
                flash("Current passcode is incorrect.", "danger")
                return redirect(url_for("dashboard"))

            file_bytes, error = decode_image_payload(image_payload)
            if error:
                flash(error, "danger")
                return redirect(url_for("dashboard"))

            encoding, encoding_error = get_face_encoding_from_bytes(file_bytes)
            if encoding_error:
                flash(encoding_error, "danger")
                return redirect(url_for("dashboard"))

            if update_user_face_profile(username, encoding):
                flash("Face profile updated successfully.", "success")
            else:
                flash("Could not update face profile. Please try again.", "danger")

            return redirect(url_for("dashboard"))

        current_password = request.form.get("current_password", "").strip()
        new_password = request.form.get("new_password", "").strip()
        confirm_password = request.form.get("confirm_password", "").strip()

        if not current_password or not new_password or not confirm_password:
            flash("All password fields are required.", "danger")
            return redirect(url_for("dashboard"))

        if not verify_user_password(username, current_password):
            flash("Current passcode is incorrect.", "danger")
            return redirect(url_for("dashboard"))

        if len(new_password) < 6:
            flash("New passcode must be at least 6 characters.", "danger")
            return redirect(url_for("dashboard"))

        if new_password != confirm_password:
            flash("New passcode and confirm passcode do not match.", "danger")
            return redirect(url_for("dashboard"))

        if current_password == new_password:
            flash("New passcode must be different from the current passcode.", "warning")
            return redirect(url_for("dashboard"))

        if update_user_password(username, new_password):
            flash("Passcode updated successfully.", "success")
        else:
            flash("Could not update passcode. Please try again.", "danger")

        return redirect(url_for("dashboard"))

    login_summary = session.get("login_summary", {})
    return render_template("dashboard.html", username=username, login_summary=login_summary)


@app.route("/logout")
def logout():
    session.pop("authenticated_user", None)
    session.pop("login_summary", None)
    flash("Logged out successfully.", "info")
    return redirect(url_for("login"))


@app.errorhandler(RequestEntityTooLarge)
def handle_request_entity_too_large(_error):
    flash("Captured data was too large. Please retry login and keep only your face in frame.", "danger")
    return redirect(url_for("login"))


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=5000)
