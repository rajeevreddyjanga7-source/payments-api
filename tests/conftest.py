import pytest

from payments_api import create_app, db


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "test.db")


@pytest.fixture
def app(db_path):
    return create_app(db_path)


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def conn(db_path, app):
    c = db.connect(db_path)
    yield c
    c.close()
