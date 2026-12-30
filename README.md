# John Jailbreak

[**Open the Sileo source**](https://johnjailbreak.github.io/repo/) · [Publishing status](https://github.com/JohnJailbreak/repo/actions/workflows/publish.yml)

A rootless iPhone tweak repository for Sileo on Dopamine. Add this URL once for all John Jailbreak tweaks.

```text
https://johnjailbreak.github.io/repo/
```

## Install from Sileo

1. On your iPhone, [open the source page](https://johnjailbreak.github.io/repo/) and tap **Add to Sileo**. On a PC, scan the QR code on that page with your iPhone.
2. If the app does not open, copy the URL. In **Sileo → Sources → +**, paste it and confirm.
3. After the refresh, search for **Aquaman** in Sileo and confirm the install. This is currently the only tweak in the [catalog](catalog.json).

[Aquaman](https://github.com/JohnJailbreak/aquaman) adds an experimental Shower Mode on iOS 16 or later. After installation or an upgrade, restart userspace from Dopamine. On a dry screen, open **Settings → Aquaman → Startup check** and confirm that the screen report count increases when you touch the screen. Follow the [phone checklist](https://github.com/JohnJailbreak/aquaman/blob/main/docs/DEVICE_TEST.md) before enabling the filter.

## Receive updates

Keep **Auto Refresh Sources** enabled in Sileo. When Sileo opens, it checks your sources. You can also pull down in **Sources**. Open **Packages**, tap **Upgrade** or **Upgrade All**, and confirm. Adding a source alone cannot silently install tweaks.

If you installed the same rootless Deb from GitHub with Sileo or Filza, keep it installed. A newer version with the same package ID will appear as an upgrade. The same version needs no action. Rootful packages remain on the individual project release pages.

## Publish another release

Publish a stable GitHub release in a project listed in [catalog.json](catalog.json). Use a new, higher `vX.Y.Z` tag, set it as the latest release and attach both of these files.

- `<package>_X.Y.Z_iphoneos-arm64.deb` with matching Package, Version and Architecture fields and a payload under `/var/jb`
- `SHA256SUMS` containing one SHA-256 entry for that filename. Both `filename` and `./filename` work.

[Publish Sileo source](.github/workflows/publish.yml) checks the listed projects at minutes 13 and 43 of each hour UTC and after every push to `main`. To publish immediately, open [Actions → Publish Sileo source](https://github.com/JohnJailbreak/repo/actions/workflows/publish.yml) and choose **Run workflow** on `main`. Scheduled runs skip deployment when nothing changed. GitHub can delay scheduled runs and [disables schedules in public repositories after 60 days of inactivity](https://docs.github.com/en/actions/managing-workflow-runs-and-deployments/managing-workflow-runs/disabling-and-enabling-a-workflow). Re-enable the workflow from Actions if that happens.

The builder compares the original Deb with both GitHub's asset digest and the project's checksum list, then inspects its control metadata and payload without installing it. It rejects downgrades and changed bytes under the same version. One previous Deb stays downloadable for clients with cached indexes. Only the latest release appears in search. A failed validation leaves the current Pages deployment in place.

GitHub Pages serves the repository over HTTPS. The flat APT `Release` manifest contains SHA-256 and SHA-512 hashes of every index. There is no separate OpenPGP signature. The trust boundary is the GitHub account, its release assets and Pages deployment.

## Add another tweak

1. Create a public project under `JohnJailbreak` that follows the release format above. Use a unique, permanent Debian package ID.
2. Add a square PNG to [icons/](icons/) and an entry to [catalog.json](catalog.json) using the Aquaman entry as a template. The project name, package ID and icon filename must each be unique.
3. Push the catalog and icon to `main`. The workflow creates the package entry, native Sileo details and web listing. No change to the source URL or workflow is necessary.

## Check the feed locally

Use Linux with Python 3.10+, `dpkg` and `zstd`. The tests use temporary packages and need no network. The builder reads public releases and writes to `build/site/`. Only the Pages artifact contains Debs.

```sh
python3 -m unittest discover -s tests -v
python3 tools/feed.py --sync
python3 tools/verify.py
python3 tools/verify.py --live
```

Use `python3 tools/feed.py` for an isolated build without the deployed state. Leave **Settings → Pages → Source** set to **GitHub Actions**. The workflow uses GitHub's built-in token and no personal access token.
