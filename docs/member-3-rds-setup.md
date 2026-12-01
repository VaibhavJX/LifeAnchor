# LifeAnchor Phase 2 — RDS Setup and Implementation Status

## Implementation status

Phase 2 was first implemented and tested against a local demo snapshot. The `member-3` branch carries those changes on top of the team's `dev` commit `0399a086ae768b99839cec83d75c1b67a3dad8a6` and uses the existing `frontend/index.html` layout.

The implementation adds PostgreSQL/SQLAlchemy persistence, Alembic migration `6235696266a3`, six relational tables with owner constraints, integer minor-unit amounts, UTC-aware timestamps, fail-closed database URL validation, and a PostgreSQL health response. LifeLedger uses PostgreSQL and retains its existing MCP tool names. The local SQLite fixture database did not exist in the source folder, so there were no records to import.

The branch includes the database module, LifeLedger integration, migration, health check, setup scripts, test suite, and `.env.example`. Git ignores the local `.env`, virtual environment, and PostgreSQL data directory.

Local verification used PostgreSQL 16 and a dedicated `lifeanchor_test` database. Seven tests passed, covering rollback, parameterized data persistence, UTC timestamps, cross-owner foreign keys, database health, and the refund demo. Alembic reported no schema drift. Live RDS verification is pending.

## Exact AWS RDS setup

Choose the network pattern that matches where FastAPI will run. RDS security groups are stateful firewalls; PostgreSQL uses TCP port 5432. Do not allow `0.0.0.0/0` or `::/0` into the database.

### Preferred production pattern: private RDS

Use this when FastAPI runs in AWS or has a private network connection to the VPC.

1. In the AWS console, select the Region that will host the application, then open **RDS → Databases → Create database → Standard create → PostgreSQL**. Pick an engine version supported by the application, a class/storage/backups appropriate to the team's budget and recovery needs, and an identifier such as `lifeanchor-db`.
2. Under **Connectivity**, select the application VPC and a DB subnet group containing private subnets in at least two Availability Zones. Set **Public access: No**. Enable storage encryption and automated backups. Set the initial database name to `lifeanchor` (or create it after provisioning if the console option is unavailable).
3. Create a dedicated DB security group, for example `lifeanchor-rds-sg`. Add only one inbound rule: **PostgreSQL / TCP / 5432 / source = the FastAPI service's security group**. The app security group must allow outbound TCP to the RDS security group on 5432. Do not use a broad VPC CIDR if a security-group reference is available.
4. For PostgreSQL 14 and older, associate a custom parameter group with `rds.force_ssl=1`; PostgreSQL 15+ defaults this setting to on, but verify the effective parameter. A parameter-group change may require a reboot. Test TLS before enforcing it.
5. Wait until RDS reports **Available**. Copy the endpoint hostname and port from **Connectivity & security**. Do not copy the master password into notes or chat.

AWS documents private RDS as VPC-only, with a DB subnet group and a security group controlling access. See [RDS public/private access](https://docs.aws.amazon.com/AmazonRDS/latest/gettingstartedguide/security-public-private.html) and [RDS VPC setup](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_VPC.WorkingWithRDSInstanceinaVPC.html).

### If the current FastAPI service remains on Render

Render services are outside the AWS VPC by default. A private RDS instance will not be reachable from Render without a separately designed private network connection. The straightforward public-endpoint option requires **Public access: Yes**, an internet-routable DB subnet group, TLS certificate verification, and a narrowly scoped DB security-group ingress rule for the Render service's outbound IPs.

1. In Render, open the FastAPI service's **Connect → Outbound** tab and inspect its outbound CIDRs. For narrower allowlisting, Render offers dedicated outbound IPs; its documentation states these require a Pro workspace or higher and have an additional monthly fee. Check the current plan and cost before enabling them.
2. In the RDS security group, add inbound TCP 5432 only from those service egress CIDRs (or dedicated IPs). Render's shared regional ranges can be wider than one service; decide if that is acceptable. If it is not, keep RDS private and move FastAPI into the VPC or establish a reviewed private connectivity design instead.
3. Do not make the database public with unrestricted ingress just to make a demo work. Render's outbound ranges and dedicated-IP details are described in [Render outbound IPs](https://render.com/docs/outbound-ip-addresses) and [Render dedicated IPs](https://render.com/docs/dedicated-ips). AWS describes RDS public access and its network prerequisites in [RDS VPC access](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_VPC.WorkingWithRDSInstanceinaVPC.html).

### Database users and initial database

Use the RDS master account only for initial setup, never as the application credential. If the database was not created with initial name `lifeanchor`, connect to the default `postgres` database as the administrator and create it:

```sql
CREATE DATABASE lifeanchor;
```

Create a separate migration role and a restricted runtime role. Apply migrations with the migration role. The app's runtime role should receive only `CONNECT` on `lifeanchor`, `USAGE` on the application schema, and the required `SELECT`, `INSERT`, `UPDATE`, and `DELETE` grants on application tables/sequences. Rotate credentials through the AWS secret manager or the team's approved secret store. Never put passwords in shell history; use an interactive `psql` password prompt or a secret manager.

### TLS certificate and connection URL

Download the current RDS CA bundle from [AWS RDS TLS certificates](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/UsingWithRDS.SSL.html) and install it at a path readable by the FastAPI process. Use `sslmode=verify-full` so the certificate chain and endpoint hostname are checked; AWS documents `sslrootcert` together with `verify-full` in [PostgreSQL SSL connections](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/PostgreSQL.Concepts.General.SSL.html).

Configure the application environment (example values are placeholders):

```dotenv
APP_ENV=production
DATABASE_URL=postgresql+psycopg://lifeanchor_app:URL_ENCODED_PASSWORD@RDS_ENDPOINT:5432/lifeanchor?sslmode=verify-full&sslrootcert=/etc/ssl/certs/global-bundle.pem&connect_timeout=10&application_name=lifeanchor
```

URL-encode reserved characters in the username/password. Store this value only in the deployment's secret environment configuration, not in `.env.example`, Git, logs, screenshots, or responses. Run the migration command as a release/pre-deploy step, then start FastAPI. A startup/health check should fail closed on an unavailable or misconfigured production database; it must not create or select a local SQLite database.

## Safe data migration plan

No ignored SQLite database file was present in the inspected local source snapshot. If the team's authoritative checkout contains one, preserve a backup before migration. It has no user ownership and stores `amount` as an integer without currency metadata. Import into a designated demo/legacy owner only after the team decides who owns those rows; do not guess ownership or import real user data. Convert an old whole-rupee integer to `amount_minor = amount * 100` only for rows known to be INR. Keep original IDs/source references where possible, preserve action history, and record migration counts. Keep the source backup until counts and representative rows are reconciled. Do not delete the SQLite source as part of the database cutover.

## Deployment prerequisites

Apply the migration with the migration role, then verify connectivity using the runtime role from the application network. The current app still uses a shared fixture owner. Complete API authentication and user isolation before connecting live Gmail or storing real user records. RDS provisioning requires separate authorization.
