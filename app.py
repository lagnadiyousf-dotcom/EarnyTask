import os
import secrets
from datetime import datetime, timedelta

import stripe
from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import LoginManager, UserMixin, current_user, login_required, login_user, logout_user
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

try:
    from authlib.integrations.flask_client import OAuth
except Exception:  # Authlib may not be installed yet
    OAuth = None

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "dev_secret_change_me")

# Database
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get("DATABASE_URL", "sqlite:///earnytask.db")
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
db = SQLAlchemy(app)

# Login
login_manager = LoginManager()
login_manager.login_view = "login"
login_manager.init_app(app)

# Stripe
stripe.api_key = os.environ.get("STRIPE_SECRET_KEY", "sk_test_51SP9xKIcq4JhIH7xwI3XFYe65gKwuo92wgv4Eyo7hwJsea34t5IsbcEm7jM3Fuu9A7UIXEzVb9XAX2X0ruc07JeI00Ayaw3XXU")
STRIPE_PRICE_MONTHLY = os.environ.get("STRIPE_PRICE_MONTHLY", "price_1SuPd5Icq4JhIH7xxg8rygdV")
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
APP_DOMAIN = os.environ.get("APP_DOMAIN", "http://127.0.0.1:5000")
FREE_LIMIT_CHILDREN = int(os.environ.get("FREE_LIMIT_CHILDREN", "1"))
FREE_LIMIT_TEMPLATES = int(os.environ.get("FREE_LIMIT_TEMPLATES", "3"))

# Google OAuth config
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
if APP_DOMAIN.startswith("http://127.0.0.1") or APP_DOMAIN.startswith("http://localhost"):
    os.environ.setdefault("AUTHLIB_INSECURE_TRANSPORT", "1")

# OAuth (Google)
oauth = OAuth(app) if OAuth else None
if oauth and GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET:
    oauth.register(
        name="google",
        client_id=GOOGLE_CLIENT_ID,
        client_secret=GOOGLE_CLIENT_SECRET,
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email profile"},
    )


# --- Models ---
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=True)
    name = db.Column(db.String(120), nullable=True)
    google_sub = db.Column(db.String(255), unique=True, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    memberships = db.relationship("Membership", backref="user", lazy=True)


class Family(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_rollover_at = db.Column(db.DateTime, nullable=True)

    memberships = db.relationship("Membership", backref="family", lazy=True, cascade="all, delete-orphan")
    children = db.relationship("Child", backref="family", lazy=True, cascade="all, delete-orphan")
    chores = db.relationship("ChoreTemplate", backref="family", lazy=True, cascade="all, delete-orphan")
    notifications = db.relationship("Notification", backref="family", lazy=True, cascade="all, delete-orphan")
    subscription = db.relationship("Subscription", backref="family", uselist=False, cascade="all, delete-orphan")


class Membership(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    family_id = db.Column(db.Integer, db.ForeignKey("family.id"), nullable=False)
    role = db.Column(db.String(20), default="parent")  # parent, child
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Child(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    family_id = db.Column(db.Integer, db.ForeignKey("family.id"), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    balance = db.Column(db.Float, default=0.0)
    goal_name = db.Column(db.String(120), default="New Goal")
    goal_amount = db.Column(db.Float, default=25.0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class ChoreTemplate(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    family_id = db.Column(db.Integer, db.ForeignKey("family.id"), nullable=False)
    title = db.Column(db.String(120), nullable=False)
    value = db.Column(db.Float, nullable=False)
    recurrence = db.Column(db.String(20), default="weekly")  # daily, weekly, monthly
    assigned_child_id = db.Column(db.Integer, db.ForeignKey("child.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    instances = db.relationship("ChoreInstance", backref="template", lazy=True, cascade="all, delete-orphan")


class ChoreInstance(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    template_id = db.Column(db.Integer, db.ForeignKey("chore_template.id"), nullable=False)
    due_date = db.Column(db.Date, nullable=False)
    status = db.Column(db.String(20), default="pending")  # pending, completed, approved
    completed_at = db.Column(db.DateTime, nullable=True)
    approved_at = db.Column(db.DateTime, nullable=True)


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    family_id = db.Column(db.Integer, db.ForeignKey("family.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    message = db.Column(db.String(255), nullable=False)
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Invite(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    family_id = db.Column(db.Integer, db.ForeignKey("family.id"), nullable=False)
    token = db.Column(db.String(255), unique=True, nullable=False)
    role = db.Column(db.String(20), default="parent")
    expires_at = db.Column(db.DateTime, nullable=True)
    used_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Achievement(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    family_id = db.Column(db.Integer, db.ForeignKey("family.id"), nullable=False)
    child_id = db.Column(db.Integer, db.ForeignKey("child.id"), nullable=False)
    code = db.Column(db.String(50), nullable=False)
    title = db.Column(db.String(120), nullable=False)
    unlocked_at = db.Column(db.DateTime, default=datetime.utcnow)


class Subscription(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    family_id = db.Column(db.Integer, db.ForeignKey("family.id"), nullable=False, unique=True)
    stripe_customer_id = db.Column(db.String(255), nullable=True)
    stripe_subscription_id = db.Column(db.String(255), nullable=True)
    status = db.Column(db.String(50), default="inactive")  # active, past_due, canceled, inactive
    current_period_end = db.Column(db.DateTime, nullable=True)


# --- Helpers ---
def _current_family():
    family_id = session.get("active_family_id")
    if not family_id:
        return None
    return Family.query.get(family_id)


def _require_family():
    family = _current_family()
    if not family:
        flash("Select or create a family to continue.", "error")
        return redirect(url_for("families"))
    return family


def _create_notification(family_id, message, user_id=None):
    note = Notification(family_id=family_id, message=message, user_id=user_id)
    db.session.add(note)
    db.session.commit()


def _next_due_date(recurrence):
    today = datetime.utcnow().date()
    if recurrence == "daily":
        return today + timedelta(days=1)
    if recurrence == "monthly":
        return today + timedelta(days=30)
    return today + timedelta(days=7)


def _run_premium_rollover_if_needed(family, is_premium):
    if not is_premium:
        return
    now = datetime.utcnow()
    if family.last_rollover_at and (now - family.last_rollover_at) < timedelta(hours=20):
        return
    templates = ChoreTemplate.query.filter_by(family_id=family.id).all()
    for template in templates:
        due_date = _next_due_date(template.recurrence)
        db.session.add(ChoreInstance(template_id=template.id, due_date=due_date))
    family.last_rollover_at = now
    db.session.commit()


def _child_approved_dates(child_id):
    instances = (
        ChoreInstance.query.join(ChoreTemplate)
        .filter(ChoreTemplate.assigned_child_id == child_id, ChoreInstance.status == "approved")
        .order_by(ChoreInstance.approved_at.desc())
        .all()
    )
    dates = []
    for inst in instances:
        if inst.approved_at:
            dates.append(inst.approved_at.date())
    return dates


def _current_streak_days(child_id):
    dates = _child_approved_dates(child_id)
    if not dates:
        return 0
    streak = 1
    for idx in range(1, len(dates)):
        if dates[idx - 1] - dates[idx] == timedelta(days=1):
            streak += 1
        else:
            break
    return streak


def _maybe_unlock_achievements(family_id, child_id):
    streak = _current_streak_days(child_id)
    milestones = {
        3: ("streak_3", "3-Day Streak"),
        7: ("streak_7", "7-Day Streak"),
        14: ("streak_14", "14-Day Streak"),
    }
    for days, (code, title) in milestones.items():
        if streak >= days:
            exists = Achievement.query.filter_by(family_id=family_id, child_id=child_id, code=code).first()
            if not exists:
                db.session.add(Achievement(family_id=family_id, child_id=child_id, code=code, title=title))
                db.session.commit()


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


# --- Auth Routes ---
@app.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        email = request.form.get("email", "").lower().strip()
        password = request.form.get("password", "")
        name = request.form.get("name", "").strip()
        if not email or not password:
            flash("Email and password are required.", "error")
            return redirect(url_for("signup"))
        if User.query.filter_by(email=email).first():
            flash("Account already exists. Please log in.", "error")
            return redirect(url_for("login"))
        user = User(email=email, password_hash=generate_password_hash(password), name=name)
        db.session.add(user)
        db.session.commit()
        login_user(user)
        return redirect(url_for("families"))
    return render_template("auth_signup.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").lower().strip()
        password = request.form.get("password", "")
        user = User.query.filter_by(email=email).first()
        if not user or not user.password_hash or not check_password_hash(user.password_hash, password):
            flash("Invalid email or password.", "error")
            return redirect(url_for("login"))
        login_user(user)
        return redirect(url_for("families"))
    return render_template("auth_login.html")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    session.pop("active_family_id", None)
    return redirect(url_for("login"))


@app.route("/login/google")
def login_google():
    if not oauth or not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        flash("Google login is not configured yet. Add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET.", "error")
        return redirect(url_for("login"))
    redirect_uri = url_for("google_callback", _external=True)
    return oauth.google.authorize_redirect(redirect_uri)


@app.route("/login/google/callback")
def google_callback():
    if not oauth or not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        abort(404)
    token = oauth.google.authorize_access_token()
    user_info = token.get("userinfo")
    if not user_info:
        user_info = oauth.google.parse_id_token(token)
    google_sub = user_info.get("sub")
    email = user_info.get("email", "").lower().strip()
    name = user_info.get("name", "")

    user = User.query.filter_by(google_sub=google_sub).first()
    if not user:
        user = User.query.filter_by(email=email).first()
    if not user:
        user = User(email=email, google_sub=google_sub, name=name)
        db.session.add(user)
        db.session.commit()
    else:
        user.google_sub = google_sub
        if name and not user.name:
            user.name = name
        db.session.commit()

    login_user(user)
    return redirect(url_for("families"))


# --- Family Routes ---
@app.route("/")
def root():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    return render_template("landing.html")


@app.route("/landing")
def landing():
    return render_template("landing.html")


@app.route("/families", methods=["GET", "POST"])
@login_required
def families():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            flash("Family name is required.", "error")
            return redirect(url_for("families"))
        family = Family(name=name)
        db.session.add(family)
        db.session.flush()
        membership = Membership(user_id=current_user.id, family_id=family.id, role="parent")
        db.session.add(membership)
        db.session.add(Subscription(family_id=family.id, status="inactive"))
        db.session.commit()
        session["active_family_id"] = family.id
        return redirect(url_for("dashboard"))

    memberships = Membership.query.filter_by(user_id=current_user.id).all()
    families_list = [m.family for m in memberships]
    subscription = None
    is_premium = False
    if session.get("active_family_id"):
        subscription = Subscription.query.filter_by(family_id=session.get("active_family_id")).first()
        is_premium = subscription and subscription.status == "active"
    invites = []
    if is_premium and session.get("active_family_id"):
        invites = Invite.query.filter_by(family_id=session.get("active_family_id")).all()
    return render_template("families.html", families=families_list, is_premium=is_premium, invites=invites)


@app.route("/families/select/<int:family_id>")
@login_required
def select_family(family_id):
    membership = Membership.query.filter_by(user_id=current_user.id, family_id=family_id).first()
    if not membership:
        flash("You don't have access to that family.", "error")
        return redirect(url_for("families"))
    session["active_family_id"] = family_id
    return redirect(url_for("dashboard"))


# --- Dashboard ---
@app.route("/dashboard")
@login_required
def dashboard():
    family = _require_family()
    if not isinstance(family, Family):
        return family

    subscription = Subscription.query.filter_by(family_id=family.id).first()
    is_premium = subscription and subscription.status == "active"
    _run_premium_rollover_if_needed(family, is_premium)
    children = Child.query.filter_by(family_id=family.id).all()
    templates = ChoreTemplate.query.filter_by(family_id=family.id).all()
    instances = (
        ChoreInstance.query.join(ChoreTemplate)
        .filter(ChoreTemplate.family_id == family.id)
        .order_by(ChoreInstance.due_date.asc())
        .all()
    )
    notifications = Notification.query.filter_by(family_id=family.id).order_by(Notification.created_at.desc()).limit(10).all()
    return render_template(
        "dashboard.html",
        family=family,
        children=children,
        templates=templates,
        chores=instances,
        notifications=notifications,
        subscription=subscription,
        is_premium=is_premium,
        free_limits={
            "children": FREE_LIMIT_CHILDREN,
            "templates": FREE_LIMIT_TEMPLATES,
        },
    )


# --- Children / Profiles ---
@app.route("/children/add", methods=["POST"])
@login_required
def add_child():
    family = _require_family()
    if not isinstance(family, Family):
        return family
    subscription = Subscription.query.filter_by(family_id=family.id).first()
    is_premium = subscription and subscription.status == "active"
    if not is_premium and Child.query.filter_by(family_id=family.id).count() >= FREE_LIMIT_CHILDREN:
        flash(f"Upgrade to Premium to add more than {FREE_LIMIT_CHILDREN} child.", "error")
        return redirect(url_for("dashboard"))
    name = request.form.get("name", "").strip()
    goal_name = request.form.get("goal_name", "New Goal").strip()
    goal_amount = float(request.form.get("goal_amount", 25))
    child = Child(family_id=family.id, name=name, goal_name=goal_name, goal_amount=goal_amount)
    db.session.add(child)
    db.session.commit()
    _create_notification(family.id, f"Added child profile for {name}.")
    return redirect(url_for("dashboard"))


# --- Chores ---
@app.route("/chores/template/add", methods=["POST"])
@login_required
def add_chore_template():
    family = _require_family()
    if not isinstance(family, Family):
        return family
    subscription = Subscription.query.filter_by(family_id=family.id).first()
    is_premium = subscription and subscription.status == "active"
    if not is_premium and ChoreTemplate.query.filter_by(family_id=family.id).count() >= FREE_LIMIT_TEMPLATES:
        flash(f"Upgrade to Premium to add more than {FREE_LIMIT_TEMPLATES} templates.", "error")
        return redirect(url_for("dashboard"))
    title = request.form.get("title", "").strip()
    value = float(request.form.get("value", 1))
    recurrence = request.form.get("recurrence", "weekly")
    assigned_child_id = request.form.get("assigned_child_id") or None
    template = ChoreTemplate(
        family_id=family.id,
        title=title,
        value=value,
        recurrence=recurrence,
        assigned_child_id=assigned_child_id,
    )
    db.session.add(template)
    db.session.flush()
    instance = ChoreInstance(template_id=template.id, due_date=_next_due_date(recurrence))
    db.session.add(instance)
    db.session.commit()
    _create_notification(family.id, f"New chore template created: {title}.")
    return redirect(url_for("dashboard"))


@app.route("/chores/<int:instance_id>/<action>")
@login_required
def chore_action(instance_id, action):
    family = _require_family()
    if not isinstance(family, Family):
        return family
    instance = ChoreInstance.query.get(instance_id)
    if not instance:
        abort(404)
    if instance.template.family_id != family.id:
        abort(403)

    if action == "complete":
        instance.status = "completed"
        instance.completed_at = datetime.utcnow()
        _create_notification(family.id, f"Chore completed: {instance.template.title}.")
    elif action == "approve":
        instance.status = "approved"
        instance.approved_at = datetime.utcnow()
        if instance.template.assigned_child_id:
            child = Child.query.get(instance.template.assigned_child_id)
            if child:
                child.balance += instance.template.value
                _maybe_unlock_achievements(family.id, child.id)
        _create_notification(family.id, f"Chore approved and paid: {instance.template.title}.")
    elif action == "delete":
        db.session.delete(instance)
    db.session.commit()
    return redirect(url_for("dashboard"))


# --- Recurrence ---
@app.route("/chores/rollover")
@login_required
def rollover_chores():
    family = _require_family()
    if not isinstance(family, Family):
        return family
    templates = ChoreTemplate.query.filter_by(family_id=family.id).all()
    for template in templates:
        due_date = _next_due_date(template.recurrence)
        db.session.add(ChoreInstance(template_id=template.id, due_date=due_date))
    db.session.commit()
    flash("New chores generated for the next cycle.", "success")
    return redirect(url_for("dashboard"))


# --- Analytics ---
@app.route("/analytics")
@login_required
def analytics():
    family = _require_family()
    if not isinstance(family, Family):
        return family
    subscription = Subscription.query.filter_by(family_id=family.id).first()
    is_premium = subscription and subscription.status == "active"
    instances = (
        ChoreInstance.query.join(ChoreTemplate)
        .filter(ChoreTemplate.family_id == family.id)
        .all()
    )
    total = len(instances)
    completed = len([c for c in instances if c.status in ["completed", "approved"]])
    approved = len([c for c in instances if c.status == "approved"])
    streaks = {}
    achievements = {}
    children = Child.query.filter_by(family_id=family.id).all()
    if is_premium:
        for child in children:
            streaks[child.id] = _current_streak_days(child.id)
            achievements[child.id] = Achievement.query.filter_by(family_id=family.id, child_id=child.id).all()
    return render_template(
        "analytics.html",
        family=family,
        total=total,
        completed=completed,
        approved=approved,
        is_premium=is_premium,
        streaks=streaks,
        achievements=achievements,
        children=children,
    )


@app.route("/plans")
@login_required
def plans():
    family = _current_family()
    subscription = None
    is_premium = False
    if family:
        subscription = Subscription.query.filter_by(family_id=family.id).first()
        is_premium = subscription and subscription.status == "active"
    return render_template(
        "plans.html",
        is_premium=is_premium,
        subscription=subscription,
        free_limits={
            "children": FREE_LIMIT_CHILDREN,
            "templates": FREE_LIMIT_TEMPLATES,
        },
    )


@app.route("/families/invite", methods=["POST"])
@login_required
def create_invite():
    family = _require_family()
    if not isinstance(family, Family):
        return family
    subscription = Subscription.query.filter_by(family_id=family.id).first()
    is_premium = subscription and subscription.status == "active"
    if not is_premium:
        flash("Invites are Premium only. Upgrade in Plans.", "error")
        return redirect(url_for("families"))
    role = request.form.get("role", "parent")
    token = secrets.token_urlsafe(24)
    invite = Invite(
        family_id=family.id,
        token=token,
        role=role,
        expires_at=datetime.utcnow() + timedelta(days=7),
    )
    db.session.add(invite)
    db.session.commit()
    flash("Invite link created.", "success")
    return redirect(url_for("families"))


@app.route("/invite/<token>")
@login_required
def accept_invite(token):
    invite = Invite.query.filter_by(token=token).first()
    if not invite or invite.used_at or (invite.expires_at and invite.expires_at < datetime.utcnow()):
        flash("Invite is invalid or expired.", "error")
        return redirect(url_for("families"))
    membership = Membership.query.filter_by(user_id=current_user.id, family_id=invite.family_id).first()
    if not membership:
        db.session.add(Membership(user_id=current_user.id, family_id=invite.family_id, role=invite.role))
    invite.used_at = datetime.utcnow()
    db.session.commit()
    flash("You joined the family!", "success")
    return redirect(url_for("families"))


# --- Stripe Subscription ---
@app.route("/billing/checkout", methods=["POST"])
@login_required
def create_checkout():
    family = _require_family()
    if not isinstance(family, Family):
        return family
    if not stripe.api_key:
        flash("Stripe is not configured.", "error")
        return redirect(url_for("dashboard"))
    try:
        checkout_session = stripe.checkout.Session.create(
            mode="subscription",
            line_items=[{"price": STRIPE_PRICE_MONTHLY, "quantity": 1}],
            success_url=APP_DOMAIN + "/billing/success?session_id={CHECKOUT_SESSION_ID}",
            cancel_url=APP_DOMAIN + "/billing/cancel",
            customer_email=current_user.email,
            metadata={"family_id": str(family.id)},
        )
    except Exception:
        flash("Stripe checkout failed. Check your keys and price ID.", "error")
        return redirect(url_for("dashboard"))
    return redirect(checkout_session.url, code=303)


@app.route("/billing/success")
@login_required
def billing_success():
    session_id = request.args.get("session_id")
    if session_id and stripe.api_key:
        try:
            checkout_session = stripe.checkout.Session.retrieve(session_id)
            family_id = checkout_session.get("metadata", {}).get("family_id")
            subscription_id = checkout_session.get("subscription")
            customer_id = checkout_session.get("customer")
            if family_id and subscription_id:
                sub = Subscription.query.filter_by(family_id=family_id).first()
                if sub:
                    sub.stripe_customer_id = customer_id
                    sub.stripe_subscription_id = subscription_id
                    sub.status = "active"
                    db.session.commit()
        except Exception:
            flash("Payment received, but we couldn't verify it yet.", "error")
            return redirect(url_for("dashboard"))
    flash("Premium activated. Welcome!", "success")
    return redirect(url_for("dashboard"))


@app.route("/billing/cancel")
@login_required
def billing_cancel():
    flash("Checkout canceled.", "error")
    return redirect(url_for("dashboard"))


@app.route("/stripe/webhook", methods=["POST"])
def stripe_webhook():
    if not STRIPE_WEBHOOK_SECRET:
        return "", 400
    payload = request.data
    sig_header = request.headers.get("Stripe-Signature")
    try:
        event = stripe.Webhook.construct_event(payload, sig_header, STRIPE_WEBHOOK_SECRET)
    except Exception:
        return "", 400

    event_type = event["type"]
    data_object = event["data"]["object"]

    if event_type == "checkout.session.completed":
        family_id = data_object.get("metadata", {}).get("family_id")
        subscription_id = data_object.get("subscription")
        customer_id = data_object.get("customer")
        if family_id:
            sub = Subscription.query.filter_by(family_id=family_id).first()
            if sub:
                sub.stripe_customer_id = customer_id
                sub.stripe_subscription_id = subscription_id
                sub.status = "active"
                db.session.commit()
    elif event_type == "customer.subscription.updated":
        subscription_id = data_object.get("id")
        status = data_object.get("status")
        current_period_end = data_object.get("current_period_end")
        sub = Subscription.query.filter_by(stripe_subscription_id=subscription_id).first()
        if sub:
            sub.status = status
            if current_period_end:
                sub.current_period_end = datetime.utcfromtimestamp(current_period_end)
            db.session.commit()

    return "", 200


@app.route("/debug/stripe")
@login_required
def debug_stripe():
    env_key = os.environ.get("STRIPE_SECRET_KEY", "")
    key_type = "missing"
    if env_key.startswith("sk_live"):
        key_type = "live"
    elif env_key.startswith("sk_test"):
        key_type = "test"
    return {
        "stripe_api_key_loaded": bool(stripe.api_key),
        "env_key_present": bool(env_key),
        "env_key_type": key_type,
        "app_domain": APP_DOMAIN,
    }


# --- Bootstrap DB ---
with app.app_context():
    if os.environ.get("RESET_DB") == "1":
        db.drop_all()
    db.create_all()


if __name__ == "__main__":
    app.run(debug=True)
