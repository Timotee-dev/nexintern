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

## Before you give it to another student

1. **Google sign-in.** While the Google OAuth app is in "Testing", only people you list can connect Gmail. Google Cloud Console > OAuth consent screen > Test users > add their Gmail address. To open it to anyone, publish the app; Google will ask for a privacy policy link (use `https://<your-service>/privacy`) and may review the Gmail send permission.
2. **Rotate keys that were ever pasted in chat or screenshots**: Tavily, Groq (LLM) and the Google client secret. Put the new ones in Render > Environment.
3. **Costs.** Each student has a daily AI budget (`LLM_USER_DAILY_USD`, default 0.25), a daily email cap (`EMAIL_DAILY_SEND_LIMIT`, 40) and all students share `SEARCH_DAILY_LIMIT` (400 searches a day). Lower or raise them in Render > Environment.
4. **Backups.** Render Postgres keeps backups on paid plans. Uploaded CVs live on the 1 GB disk at /var/data.
5. **Check it works** as the student would: register with their email, confirm the email, connect Gmail, start "Keep searching for me", approve one application.
6. The public pages `/privacy` and `/terms` are in `backend/webapp/assets/app.js`. Edit the contact address there if it should not be yours.
