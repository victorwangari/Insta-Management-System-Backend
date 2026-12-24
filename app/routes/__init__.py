from app.routes.health import health_bp
from app.routes.auth import auth_bp
from app.routes.customers import customers_bp
from app.routes.jobs import jobs_bp
from app.routes.employees import employees_bp
from app.routes.carpet_photos import carpet_photos_bp
from app.routes.users import users_bp


def register_routes(app):
    app.register_blueprint(health_bp, url_prefix="/api")
    app.register_blueprint(auth_bp, url_prefix="/api")
    app.register_blueprint(customers_bp, url_prefix="/api")
    app.register_blueprint(jobs_bp, url_prefix="/api")
    app.register_blueprint(employees_bp, url_prefix="/api")
    app.register_blueprint(carpet_photos_bp, url_prefix="/api")

    app.register_blueprint(users_bp, url_prefix="/api")
