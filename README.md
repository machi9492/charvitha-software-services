# CHARIVATHA Software Services (Flask)
pip install -r requirements.txt  ->  edit .env  ->  python app.py  (http://127.0.0.1:5000)
Admin: /admin   Production: gunicorn app:app
On Render: set DATABASE=/var/data/charivatha.db and UPLOAD_DIR=/var/data/uploads with a Persistent Disk mounted at /var/data.
