from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
import os

db = SQLAlchemy()
migrate = Migrate()


def create_app(test_config: dict | None = None) -> Flask:
	app = Flask(__name__)
	if "DATABASE_URL" in os.environ:
		default_uri = os.environ["DATABASE_URL"]
	else:
		db_path = os.path.join(os.path.abspath(os.path.dirname(__file__)), "..", "pomodoro.db")
		default_uri = f"sqlite:///{os.path.abspath(db_path)}"
	app.config.setdefault("SQLALCHEMY_DATABASE_URI", default_uri)
	app.config.setdefault("SQLALCHEMY_TRACK_MODIFICATIONS", False)

	if test_config:
		app.config.update(test_config)

	db.init_app(app)
	migrate.init_app(app, db)

	# ルート: 暫定トップページ
	@app.route("/")
	def index():  # pragma: no cover - trivial
		from flask import render_template
		return render_template("index.html")

	return app


class Session(db.Model):  # type: ignore
	__tablename__ = "sessions"
	id = db.Column(db.Integer, primary_key=True)
	type = db.Column(db.String(20), nullable=False)  # FOCUS, SHORT_BREAK, LONG_BREAK
	planned_duration_sec = db.Column(db.Integer, nullable=False)
	start_time = db.Column(db.DateTime(timezone=True), nullable=False)
	end_time = db.Column(db.DateTime(timezone=True))
	status = db.Column(db.String(20), nullable=False)  # RUNNING, PAUSED, COMPLETED, CANCELED
	accumulated_pause_sec = db.Column(db.Integer, nullable=False, default=0)
	last_paused_at = db.Column(db.DateTime(timezone=True))
	created_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now())
	updated_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now(), onupdate=db.func.now())

	def __repr__(self) -> str:  # pragma: no cover
		return f"<Session id={self.id} type={self.type} status={self.status}>"


if __name__ == "__main__":  # pragma: no cover
	app = create_app()
	app.run(debug=True)

