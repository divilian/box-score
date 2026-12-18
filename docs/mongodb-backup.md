# Box Score MongoDB backups

This runbook covers backing up Box Score’s `boxing` database and testing recovery. The schedule, retention periods, and storage options below are proposed defaults. Test a restore before relying on the backups.

## Backup schedule and storage

- Use `mongodump` to create a compressed archive of `boxing`. It includes the documents, collection options such as validators, and index definitions. If MongoDB is standalone, pause all writes to `boxing` during the dump so `boxers` and `fights` reflect the same state. Keep separate, clearly labeled backup histories for development and production if both contain valuable data. [MongoDB backup and restore guidance](https://www.mongodb.com/docs/manual/tutorial/backup-and-restore-tools/)
- Keep a local copy for quick recovery and an encrypted off-site copy with deletion protection. An encrypted removable drive stored off-site and disconnected between backups is another option. Keep the decryption key accessible even if you lose the original machine. [CISA ransomware recovery guidance](https://www.cisa.gov/sites/default/files/2025-03/StopRansomware-Guide%20508.pdf#page=5)
- The proposed schedule is one backup per night, plus an additional backup after substantial research or imports. Start by retaining 14 nightly, 8 weekly, and 12 monthly backups. With successful nightly off-site copies, an off-site recovery could lose up to about a day of changes. Once automated, alert when a dump or off-site copy fails or when the latest off-site backup is overdue.

## First backup and restore drill

Run the commands from a private backup directory outside the Git checkout. Set `SOURCE_MONGO_HOST` to the confirmed source `host:port` and `RESTORE_MONGO_HOST` to the `host:port` of a separate, disposable MongoDB instance. The example generates a fresh restore database name using the UTC timestamp. Add the appropriate authentication options if the instances require them. Keep actual hostnames, bucket names, credentials, encryption keys, and archives outside Git.

```bash
umask 077
timestamp=$(date -u +%Y%m%dT%H%M%SZ)
archive="boxing-$timestamp.archive.gz"
restore_db="boxing_restore_$timestamp"

mongodump --host "${SOURCE_MONGO_HOST:?Set the confirmed source host:port}" \
  --db boxing --archive="$archive" --gzip &&
mongorestore --host "${RESTORE_MONGO_HOST:?Set the disposable restore host:port}" \
  --archive="$archive" --gzip \
  --nsInclude='boxing.*' --nsFrom='boxing.*' --nsTo="$restore_db.*" \
  --stopOnError
```

`umask 077` restricts access to newly created files, `--gzip` compresses the archive, and `--nsTo` restores the collections under a fresh database name. Encrypt the archive before transferring it off-site. [MongoDB restore examples](https://www.mongodb.com/docs/database-tools/mongorestore/mongorestore-examples/)

Record the `boxers` and `fights` counts during the backup window and compare them with the restored counts. Check that fight participant slugs resolve to boxer documents and that collection validators and the unique slug and fight-key indexes are present. Load a few profiles in a Box Score instance configured to use the restored database. Record how long recovery takes. Repeat the drill monthly at first, retrieving and decrypting the off-site copy so the drill covers that part of recovery too.

## Schedule the nightly backup

After a manual dump and restore succeed, you can schedule a local backup script. The example assumes you have created and tested `~/backup_boxscore/backup.sh`. Open your user crontab on the machine running MongoDB.

```bash
VISUAL=vim crontab -e
```

This example runs `backup.sh` from `~/backup_boxscore` at 2:15 a.m. in cron's timezone. Choose a time when imports and edits are paused.

```cron
15 2 * * * cd "$HOME/backup_boxscore" && /bin/bash backup.sh >> backup.log 2>&1
```

Both normal output and errors go to `~/backup_boxscore/backup.log`. Cron can have a shorter `PATH` than your interactive shell. Use `command -v mongodump` to find the executable and put its absolute path in `backup.sh` if cron cannot find it. Check the log and archive after the first scheduled run, then set up an alert for a failed or overdue backup. [Linux crontab reference](https://www.man7.org/linux/man-pages/man5/crontab.5.html)

With date-only archive names such as `boxing-2026-12-17.archive.gz`, configure `backup.sh` to refuse to replace an existing archive for that UTC date. Have it write to a temporary filename and move the archive into place only after `mongodump` succeeds. Upload only the finished archive. If you want to keep multiple backups on the same day, include the time in the filename.

## Keep an off-site copy

One option for unattended backups is a private S3 bucket with Object Lock and a default retention period. Encrypt each finished archive locally before uploading it. Give the nightly job upload credentials without permission to delete backups or change the retention policy. Keep the decryption key somewhere you can reach after losing the database machine. Test the whole recovery path by downloading, decrypting, and restoring an off-site copy. [Amazon S3 Object Lock](https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock.html)

For a simpler first off-site copy, put an encrypted archive on an external drive, disconnect it, and keep it at another location. Refresh it regularly and after substantial imports or research sessions. The off-site copy protects changes through the date of the last successful copy. [CISA backup guidance](https://www.cisa.gov/sites/default/files/2025-03/StopRansomware-Guide%20508.pdf#page=5)
