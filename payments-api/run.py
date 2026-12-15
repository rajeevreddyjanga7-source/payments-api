import logging

from payments_api import create_app

logging.basicConfig(level=logging.INFO, format="%(message)s")
app = create_app("payments.db")

if __name__ == "__main__":
    app.run(debug=False)
