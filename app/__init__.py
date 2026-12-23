from dotenv import load_dotenv

load_dotenv()

from flask import Flask
from flask_cors import CORS

from app.config import config_by_name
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

    CORS(
        app,
        resources={
            r"/api/*": {
                "origins": [app.config["FRONTEND_URL"]]
            }
        },
        supports_credentials=True,
    )

    db.init_app(app)
    migrate.init_app(app, db)
    jwt.init_app(app)

    register_routes(app)

    return app
