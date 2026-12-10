# Running Analysis on Kubernetes

`deploy/kubernetes/` holds the same stack as `deploy/docker-compose.yml`, as Kubernetes manifests (plain YAML with
a `kustomization.yaml`, so `kubectl apply -k` takes it as is). The Docker image is the same one: nothing in the
code changes between Docker and Kubernetes.

| Compose service | Kubernetes | File |
|---|---|---|
| `storage-db` (PostgreSQL, the system database) | StatefulSet `analysis-db` + headless Service | `postgres.yaml` |
| `worker` (background and scheduled reports, the scheduler, table updates) | Deployment `analysis-worker` + internal Service | `worker.yaml` |
| `web` (what people and API clients reach) | Deployment `analysis-web` + Service + autoscaler + disruption budget | `web.yaml` |
| `python-runner` (Analytics Python scripts, cut off) | Deployment `analysis-python-runner` + a deny-all network policy | `python-runner.yaml`, `network-policies.yaml` |
| `proxy` (nginx, HTTPS) | Ingress (ingress-nginx) | `ingress.yaml` |
| volumes `analytics`, `exports`, `backups`, `pyjobs` | PersistentVolumeClaims (ReadWriteMany) | `storage.yaml` |
| `deploy/.env` | Secret `analysis-secrets` + ConfigMap `analysis-config` | `secrets.env` (never committed), `config.yaml` |

## What you need

- A cluster on Kubernetes 1.27 or newer, and `kubectl`.
- A **storage class with ReadWriteMany** (NFS, Azure Files, Amazon EFS, Google Filestore, CephFS, Longhorn…): web,
  worker and python-runner pods on different nodes use the same folders at the same time.
- An **ingress controller**. The file is written for ingress-nginx; for another, change `ingressClassName` and the
  annotations in `ingress.yaml`.
- A network plugin that enforces **NetworkPolicy** (Calico, Cilium, and most managed clusters). Without one, the
  python-runner is not cut off from the network.
- The **metrics server** for the web autoscaler (most managed clusters have it).
- A container **registry** the cluster can pull from.

## 1. The image

Each release publishes the image on `ghcr.io/mubashir-anwar/analysis` (docs/CI_CD.md), and `kustomization.yaml` already
names it with the version of this copy of the code:

```yaml
images:
  - name: analysis
    newName: ghcr.io/mubashir-anwar/analysis
    newTag: "0.3.0"
```

Before the first release there is nothing there yet, and a package on ghcr.io starts private: make it public on its page
(Package settings → Change visibility), or give the cluster a pull secret.

**Your own registry** instead (a changed version, or a cluster with no way out):

```bash
docker build -t registry.example.com/analysis:0.3.0 .
docker push registry.example.com/analysis:0.3.0
```

Then set `newName: registry.example.com/analysis` in `kustomization.yaml`. A private registry also needs an
`imagePullSecrets` entry on the pods (or on the namespace's default service account).

## 2. Storage

Name your ReadWriteMany class in each claim of `storage.yaml`:

```yaml
spec:
  storageClassName: nfs-client      # your RWX class
  accessModes: [ReadWriteMany]
```

Sizes: `analytics` grows with the datasets (about the size of the imported data, compressed), `exports` with the
files of background runs, `backups` with one system-database backup per upgrade. `pyjobs` stays small.

The pods run as user 10001 and the python-runner as user 65534 (nobody); both share group 10001 through `fsGroup`,
so both can write in the job folder. Some NFS servers ignore `fsGroup`: there, make the exported folder writable by
group 10001 (or `chmod 0777` the `pyjobs` folder only, as the image does).

## 3. Secrets

```bash
python deploy/make_env.py --file deploy/kubernetes/secrets.env --url https://reports.example.com
kubectl apply -f deploy/kubernetes/namespace.yaml
kubectl -n analysis create secret generic analysis-secrets --from-env-file=deploy/kubernetes/secrets.env
```

`make_env.py` writes new random values for the system database password, the session and access secrets, the admin
token and `REPORTING_SECRETS_KEY`, and lists the optional settings (mail server, alerts, time zone) as comments:
remove the `#` and fill them in before you create the Secret. **Keep a copy of `REPORTING_SECRETS_KEY`**: without it
every data-source password must be entered again. `secrets.env` is in `.gitignore`; never commit it.

Changing a secret later: edit the file, then
`kubectl -n analysis create secret generic analysis-secrets --from-env-file=deploy/kubernetes/secrets.env --dry-run=client -o yaml | kubectl apply -f -`
and `kubectl -n analysis rollout restart deploy/analysis-worker deploy/analysis-web`.

## 4. HTTPS

Put your address in `ingress.yaml` (both `hosts` and `host`) and the certificate in a Secret:

```bash
kubectl -n analysis create secret tls analysis-tls --cert=fullchain.pem --key=privkey.pem
```

With cert-manager, add the annotation `cert-manager.io/cluster-issuer: <your issuer>` to the Ingress instead.

## 5. Start

```bash
kubectl apply -k deploy/kubernetes
kubectl -n analysis rollout status statefulset/analysis-db
kubectl -n analysis rollout status deploy/analysis-worker
kubectl -n analysis rollout status deploy/analysis-web
kubectl -n analysis exec deploy/analysis-worker -- python -m backend.app.setup      # the first sign-in (24 hours)
```

The worker makes the tables on its first start; the web pods wait for it (their `wait-for-worker` step) and then
start. Open your address, sign in with the setup admin the last command printed, and create your own admin.

## How it stays safe

- The namespace enforces Pod Security **restricted**: no pod runs as root, every container drops all capabilities,
  cannot gain privileges and runs with the default seccomp profile. No pod gets a service-account token.
- The **python-runner** has no network at all (a policy with no ingress and no egress), no secrets, a read-only file
  system, user nobody, and limits on CPU, memory and disk. It sees only the job folder. When it is not running, a
  script does not run (`REPORTING_PYTHON_REQUIRE_ISOLATION`).
- Only web and worker pods may reach the system database; only web pods may reach the worker. People reach only the
  web pods, and only through the ingress controller (namespace `ingress-nginx`; another one: change the label in
  `network-policies.yaml`).
- `tests/test_kubernetes_manifests.py` checks these rules on every change, and CI starts the whole stack on a real
  (one-machine) cluster, waits until every part is ready, and checks that the Python runner cannot reach the database.
  `deploy/kubernetes-ci/` holds the small sizes it uses; it is not for real use.

## Scaling

- **Web:** the autoscaler keeps 2 to 14 pods, adding them above 70% CPU. Change `minReplicas`/`maxReplicas` in
  `web.yaml`. The pods spread over nodes, and a disruption budget keeps at least one up during node upgrades.
- **Worker:** `kubectl -n analysis scale deploy/analysis-worker --replicas=3` for many background or scheduled
  reports. One worker at a time holds the scheduler; any of them takes queued runs.
- **Database connections:** each pod opens up to 20 (15 for table rows, plus
  `REPORTING_DOCUMENT_CONNECTIONS`, 4 at first). Keep (web pods + 1 during an upgrade + worker pods) × 20 under `max_connections` in
  `postgres.yaml` (400). **Admin → Capacity** plans the numbers for a given number of people.
- **Memory:** each web and worker pod asks for 2 GiB and may use up to 8 GiB (Analytics queries on big datasets).
  Raise or lower `resources` in the two files to match your datasets.

### Traffic limits: what is counted where

Not every limit counts the same thing. Before you set numbers, know whose number it is:

| Limit | Counted | With N web pods |
|---|---|---|
| Ingress `limit-rps`, `limit-connections` (`ingress.yaml`) | per visitor address, by each ingress controller pod | number × controller pods |
| `REPORTING_TRAFFIC_MAX_PER_SECOND` (100) | by each web pod | **100 × N** for the whole installation |
| `REPORTING_TRAFFIC_ANON_PER_MINUTE` (600) | per visitor address, by each web pod | up to 600 × N for one address |
| `REPORTING_TRAFFIC_WRONG_KEYS` (20), and the block it makes | per visitor address, by each web pod | up to 20 × N wrong keys before the address is blocked everywhere |
| A block made by hand (Admin → Traffic) | shared (system database) | holds on every pod within 5 seconds |
| API keys: per minute, per second, per day | shared (system database or Redis) | the number itself |
| Wrong passwords, forms, account requests | shared (system database) | the number itself |

Example: the autoscaler keeps 2 to 14 pods, so with the default of 100 the installation accepts 200 calls a second at
its smallest and 1,400 at its largest. To hold it at 700 whatever the number of pods, set 50 (14 × 50) and limit the rest
at the ingress.

A limit that must hold for everything together belongs in front of the pods: the load balancer, a cloud WAF, or
the ingress annotations. `ingress.yaml` already sets a limit per visitor, and `deploy/nginx.conf` (Docker Compose) one
per visitor, one for the sign-in forms and one for the whole installation.

### Memory, and why a pod is not killed under load

Give every web and worker container a memory limit (`resources.limits.memory`); keep `requests.memory` close to it.
The service reads the pod's CPU quota and memory limit from its cgroup, plans analytics queries, imports and reports
to fit in 70% of the limit, answers new heavy work "busy" (503 + Retry-After) above 85%, and takes itself out of the
Service through `/ready` above 95% until it recovers. Details, settings and a measured crash test:
docs/ARCHITECTURE_LOAD_AND_TOKENS.md.

## Upgrades

1. Set the new version in `kustomization.yaml` (`newTag`), or take the new release's files.
2. `kubectl apply -k deploy/kubernetes`.
3. The worker is replaced first-stop-then-start (`Recreate`): the new one writes a backup of the system database to
   the `backups` folder, then updates the tables. The web pods roll one at a time and never drop below the current
   number (`maxUnavailable: 0`).
4. Follow it: `kubectl -n analysis rollout status deploy/analysis-worker` and the same for `analysis-web`.

Restoring a backup: stop the web pods (`kubectl -n analysis scale deploy/analysis-web --replicas=0`; the autoscaler
starts them again once you raise it back), then
`kubectl -n analysis exec deploy/analysis-worker -- python -m backend.app.db.recovery status` and the `restore`
command from [DEPLOYMENT.md](../DEPLOYMENT.md#upgrades-backup-resume-and-restore).

## A managed PostgreSQL instead

For production a managed database (or a PostgreSQL operator with backups and a standby) is better than one pod:

1. Remove `postgres.yaml` from `resources:` in `kustomization.yaml`.
2. In `web.yaml` and `worker.yaml`, set `REPORTING_STORAGE_URL` to your database
   (`postgresql://reporting:$(STORAGE_DB_PASSWORD)@db.example.com:5432/reporting?sslmode=require`).
3. Keep `STORAGE_DB_PASSWORD` in `secrets.env` as that database's password.
4. If the database is outside the cluster, nothing else changes; the `analysis-db-from-app-only` policy then has no
   pods to protect and can stay.

## Checking it

```bash
kubectl -n analysis get pods
kubectl -n analysis logs deploy/analysis-worker --tail=50
kubectl -n analysis logs deploy/analysis-python-runner --tail=20     # "Python runner …: jobs in /data/pyjobs", no "heartbeat failed"
```

**Admin → Monitoring** shows the instances, the runs and the queue; when no python-runner is alive, a Python step says so. `/metrics` on each pod answers a
collector that sends `REPORTING_METRICS_TOKEN` (set it in `secrets.env`).
