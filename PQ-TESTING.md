# Print Queue - test build (branch `feature/print-queue`)

Runs the branch build **instead of** the normal PrintFloor, on a **copy** of your data. Going back = stop this one,
start the normal one; nothing in your normal data changes.

## 1. Get the compose file onto the NAS
Make a folder, e.g. `/mnt/<pool>/apps/pf-printfloor-pq`, and download just the compose file into it:
```sh
sudo mkdir -p /mnt/<pool>/apps/pf-printfloor-pq && cd /mnt/<pool>/apps/pf-printfloor-pq
sudo curl -fLO https://raw.githubusercontent.com/pomeroyfamily/pf-printfloor/feature/print-queue/docker-compose.pq-test.yml
```
Docker builds the app straight from the `feature/print-queue` branch on GitHub.
If the build says it can't use a git URL, clone instead and build from the clone:
`sudo git clone -b feature/print-queue https://github.com/pomeroyfamily/pf-printfloor.git src` and change
`build:` to `./src` (then `sudo git -C src pull` before each update).

## 2. Set the models folder
Edit `docker-compose.pq-test.yml`: change `/path/to/3DPrint` to the NAS folder your PCs see as `Y:\3DPrint`.

## 3. Copy your data and switch over (TrueNAS shell)
```sh
cd /mnt/<pool>/apps/pf-printfloor-pq
sudo docker volume ls | grep printfloor          # your live data volume, e.g. pf-printfloor_printfloor-data
LIVE=pf-printfloor_printfloor-data               # <- the name from the line above
sudo docker stop pf-printfloor
sudo docker volume create pf-printfloor-pq-data
sudo docker run --rm -v $LIVE:/from:ro -v pf-printfloor-pq-data:/to alpine sh -c 'cp -a /from/. /to/ && chown 568:568 /to'
sudo docker compose -f docker-compose.pq-test.yml up -d --build
```
Open `http://<NAS>:8765` as usual. The **Queue** button is next to Cameras.

## 4. First-time setup (gear > Print queue, or Queue settings)
- **Printers:** add the ones you want in the queue (none are added by default).
- **File locations:** Name `NAS`, Folder `/models`, Shown as `Y:\3DPrint`.
- Categories start as Next / Customer / Resupply / Filler; rename, reprioritize, add or remove there.

## Updating the test build
`sudo docker compose -f docker-compose.pq-test.yml up -d --build` (pulls the newest branch code and rebuilds).

## Going back to the normal PrintFloor
```sh
sudo docker compose -f docker-compose.pq-test.yml down
sudo docker start pf-printfloor
```
(Queue data stays in the `pf-printfloor-pq-data` volume for next time.)
