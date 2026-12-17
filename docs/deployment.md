# Deploy Box Score on Linux

This guide uses Apache for public HTTP and HTTPS, Gunicorn for the Flask app,
and a local MongoDB instance. The examples assume Bash and Debian or Ubuntu.
Replace `OWNER`, `deployment-host`, and `boxscore.example.com` with your own
repository owner, SSH host, and site hostname.

Install and start [MongoDB Community Edition](https://www.mongodb.com/docs/manual/administration/install-community/)
on the deployment host. Install the [MongoDB Database Tools](https://www.mongodb.com/docs/database-tools/)
on both hosts if you are transferring data.

## Set up the checkout and Python environment

Clone over SSH. The final argument specifies the checkout directory.

```bash
git clone git@github.com:OWNER/box-score.git boxscore
cd boxscore
sudo apt install apache2 direnv
python3 --version
python3 -m venv "$HOME/venvs/boxscore"
```

If system Python needs its virtual environment module, install `python3-venv`
and retry. If you use pyenv, install and select your Python version before
creating the environment. See the [pyenv setup and build prerequisites](https://github.com/pyenv/pyenv#installation).

Open the checkout's `.envrc` with `vim .envrc` and make sure it points to
your virtual environment. `PATH_add bin` makes project commands available while
you are in the checkout.

```bash
export VIRTUAL_ENV="$HOME/venvs/boxscore"
PATH_add bin
PATH_add "$VIRTUAL_ENV/bin"
```

Open `~/.bashrc` with Vim and add the direnv hook at the end, after any pyenv
initialization. [Direnv Bash setup](https://direnv.net/docs/hook.html#bash)

```bash
eval "$(direnv hook bash)"
```

From the project root, load the hook, approve the project configuration, and
verify that pip lives inside the virtual environment before installing packages.

```bash
source ~/.bashrc
direnv allow .
direnv exec . python -m pip --version
direnv exec . python -m pip install -r requirements.txt
direnv exec . python -m pip install gunicorn
```

An externally managed Python error usually means the command reached system
Python. Check the virtual environment and `direnv status` before retrying.
Create a host-specific `BOXSCORE_SECRET_KEY` in a private `.env` file using the
[README instructions](../README.md#session-signing-key). Set any custom
`MONGO_URI` in the process environment.

## Transfer the database to a fresh host

The app defaults to `mongodb://localhost:27017/` and the `boxing` database.
Keep MongoDB bound to loopback. Use matching MongoDB server and Database Tools
versions for the archive transfer. If the destination already has Box Score data,
review it before restoring. See [data management](data-management.md) for
backup and import policy. [MongoDB archive compatibility](https://www.mongodb.com/docs/database-tools/mongodump/mongodump-behavior/)

Pause writes on the source for the final dump. Run this from the source host.

```bash
archive="boxing-$(date -u +%Y%m%dT%H%M%SZ).archive.gz"
(umask 077; mongodump --host 127.0.0.1 --db boxing --gzip --archive="$HOME/$archive") &&
  scp -p "$HOME/$archive" deployment-host:
```

On the destination, check that the target database has no collections.

```bash
mongosh 'mongodb://127.0.0.1:27017/boxing' --quiet --eval 'db.getCollectionNames()'
```

If the destination is empty, set `archive` to the file you copied and preview
the restore. If MongoDB requires authentication, supply the account and
authentication database and let the tools prompt for the password.

```bash
archive="$HOME/boxing-YYYYMMDDTHHMMSSZ.archive.gz"
mongorestore --host 127.0.0.1 --gzip --archive="$archive" \
  --nsInclude='boxing.*' --dryRun --verbose
```

After the preview lists `boxing.boxers` and `boxing.fights`, run the restore.
The archive carries the collection options and indexes. [MongoDB restore reference](https://www.mongodb.com/docs/database-tools/mongorestore/)

```bash
mongorestore --host 127.0.0.1 --gzip --archive="$archive" \
  --nsInclude='boxing.*' --stopOnError
```

Check the restore summary for failures. Compare these counts on both hosts.

```bash
mongosh 'mongodb://127.0.0.1:27017/boxing' --quiet \
  --eval 'printjson({boxers: db.boxers.countDocuments({}), fights: db.fights.countDocuments({})})'
```

## Run Gunicorn

From the checkout root, run Gunicorn on loopback. `--access-logfile -` sends
HTTP request logs to the terminal, where the app's output also appears.

```bash
direnv exec . python -m gunicorn \
  --bind 127.0.0.1:5000 \
  --access-logfile - \
  'app:create_app()'
```

For a local launcher, use `vim bin/runbox.sh` to save those lines under
`#!/usr/bin/env bash` and prefix the command with `exec`. Run
`chmod +x bin/runbox.sh`. This Bash alias lets you launch it from elsewhere.

```bash
alias box='cd "$HOME/boxscore" && ./bin/runbox.sh'
```

Using both the script path and `direnv exec .` lets the alias work before Bash
reaches its next prompt and the direnv hook updates `PATH`. Gunicorn runs in the
foreground. To pick up new code, stop it with Ctrl+C, run `git pull --ff-only`
and reinstall from `requirements.txt` if the dependencies changed, then restart
Gunicorn. [Gunicorn's Flask deployment guide](https://flask.palletsprojects.com/en/stable/deploying/gunicorn/)

## Route public HTTP through Apache

If an existing public hostname already resolves to the server, add a DNS
`CNAME` named `boxscore` pointing to that hostname. For example, give
`boxscore.example.com` the target `example.com`. Verify the record with
`dig +short boxscore.example.com CNAME`.

For public access, allow TCP 80 and 443 through the host firewall and any
upstream firewall. If you are enabling UFW over SSH, confirm that it has an
allow rule for the actual SSH port first and test a new SSH connection before
closing the current one. The application port 5000 stays on loopback.

```bash
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw status verbose
```

Use `sudo vim /etc/apache2/sites-available/boxscore.conf` to create a dedicated
virtual host. Keep the existing virtual hosts for other sites.

```apache
<VirtualHost *:80>
    ServerName boxscore.example.com

    ProxyPreserveHost On
    ProxyPass / http://127.0.0.1:5000/
    ProxyPassReverse / http://127.0.0.1:5000/
</VirtualHost>
```

Enable the proxy modules and the site. Reload after the configuration check
passes. [Apache reverse proxy guide](https://httpd.apache.org/docs/2.4/howto/reverse_proxy.html)

```bash
sudo a2enmod proxy proxy_http
sudo a2ensite boxscore.conf
sudo apache2ctl configtest && sudo systemctl reload apache2
sudo apache2ctl -S
```

Look for the Box Score hostname under `*:80`. With Gunicorn running, test
through Apache on the host, then try the public URL.

```bash
curl -i --resolve boxscore.example.com:80:127.0.0.1 http://boxscore.example.com/
curl -i http://boxscore.example.com/
```

Both requests should return Box Score's HTML. If Apache serves the default
site, check the hostname and virtual host in `apache2ctl -S`. If it returns
`503 Service Unavailable`, test the backend with
`curl -i http://127.0.0.1:5000/` and check the Gunicorn terminal.

## Add HTTPS

Once public HTTP works, use Certbot with the Apache plugin to issue a
certificate covering the Box Score hostname. `--no-redirect` keeps HTTP
available alongside HTTPS. [Certbot for Apache](https://certbot.eff.org/instructions?ws=apache&os=pip) · [Certbot options](https://eff-certbot.readthedocs.io/en/stable/using.html)

```bash
sudo certbot --apache -d boxscore.example.com --no-redirect
curl -i https://boxscore.example.com/
sudo certbot renew --dry-run
```

Check that HTTPS returns Box Score's HTML with a valid certificate and open a
boxer profile to verify the app can read its data.
