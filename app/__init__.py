from dotenv import load_dotenv

load_dotenv()

from flask import Flask
from flask_cors import CORS

from app.config import config_by_name
from app.commands import register_commands
from app.extensions import db, jwt, migrate
from app.routes import register_routes


def create_app(config_name="development", test_config=None):
    app = Flask(__name__)

    config_class = config_by_name.get(
        config_name,
        config_by_name["development"]
    )
    app.config.from_object(config_class)

    if test_config:
        app.config.update(test_config)

    allowed_origins = {
        app.config["FRONTEND_URL"],
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    }

    CORS(
        app,
        resources={
            r"/api/*": {
                "origins": list(allowed_origins),
                "allow_headers": ["Content-Type", "Authorization"],
                "methods": ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            }
        },
        supports_credentials=True,
    )

    db.init_app(app)
    migrate.init_app(app, db)
    jwt.init_app(app)

    register_routes(app)
    register_commands(app)

    return app
