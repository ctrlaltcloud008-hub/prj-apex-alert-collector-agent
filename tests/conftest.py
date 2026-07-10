import os

# Keep tests hermetic: never attach Cloud Logging when importing the app.
os.environ.setdefault("ENV", "local")
