# CHARIVATHA Software Services (Flask)
pip install -r requirements.txt  ->  edit .env  ->  python app.py  (http://127.0.0.1:5000)
Admin: /charvitha-admin (set ADMIN_PATH in .env; not linked from the public site)   Production: gunicorn app:app
On Render: set DATABASE=/var/data/charivatha.db and UPLOAD_DIR=/var/data/uploads with a Persistent Disk mounted at /var/data.

Admin subdomain: set ADMIN_HOST=admin.yourdomain.in in Render Environment, add that domain under Custom Domains, and CNAME `admin` -> your-service.onrender.com in DNS. The public domain then returns 404 for admin URLs.
