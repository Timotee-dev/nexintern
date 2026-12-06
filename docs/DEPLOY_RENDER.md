# Deploying NexIntern on Render

1. Push this project to an empty GitHub repo (the repo root is the `nexintern` folder, the one containing `render.yaml`).
2. Render dashboard > New > Blueprint > pick the repo. Render reads `render.yaml`, creates the web service and the Postgres database.
3. It asks for the secret values. Use the same ones as your local `.env`, except:
   - `GOOGLE_REDIRECT_URI` = `https://<your-service>.onrender.com/api/v1/email/callback/`
   - `FRONTEND_URL` = `https://<your-service>.onrender.com`
   - `TOKEN_ENCRYPTION_KEY` = output of `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
4. Add the same redirect URI in Google Cloud Console > Credentials > your OAuth client.
5. First deploy runs migrations automatically. Then create the admin: Render > service > Shell > `python manage.py createsuperuser`.
6. Own domain (optional): add it in Render > Settings > Custom Domains, and set `CUSTOM_DOMAIN=yourdomain.com` as an environment variable.

Updating later: `git push`. Render rebuilds and restarts by itself.
