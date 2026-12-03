# unifi-cli

A small, dependency-free command-line tool for the **local API of a UniFi OS console**
(built and tested against a **UniFi Cloud Gateway Fiber / UCG-Fiber**, should work on
UDM / UDM-Pro / UCG-Ultra / UCG-Max and other UniFi OS gateways).

## Why

The UniFi web UI is fine for clicking around, but it is awkward for:

- quickly answering "what's on my network / which rules do I have" from a terminal;
- scripting or reviewing changes, and keeping JSON snapshots of the config to diff;
- letting an AI coding agent (Claude Code, etc.) read and change gateway settings
  safely. Every write is a **dry run by default** and needs an explicit `--yes`.

It talks directly to the console on your LAN. No cloud account and no third-party
service are involved, and it uses only the Python 3 standard library.

## Install

```sh
git clone https://github.com/tanaev/unifi-cli.git
cd unifi-cli
chmod +x unifi.py
ln -s "$PWD/unifi.py" ~/.local/bin/unifi   # or anywhere on your PATH
```

Requires Python 3.8+.

## Setup

```sh
unifi setup
```

The interactive setup:

1. suggests your default gateway as the console address and checks that a UniFi OS
   console answers there;
2. asks for the auth method:
   - **API key (recommended):** in the UniFi OS web UI go to
     **Settings → Control Plane → Integrations → Create API Key**;
   - **local admin username/password:** use a dedicated *local* account without 2FA;
3. tests the credentials against the Network application;
4. saves `~/.config/unifi/config.json` with mode `600`.

You can also skip the file and use environment variables instead: `UNIFI_HOST`,
`UNIFI_API_KEY` (or `UNIFI_USER` + `UNIFI_PASS`), `UNIFI_SITE`.

Check the connection:

```sh
unifi whoami
```

The console uses a self-signed certificate, so TLS verification is disabled. Only point
the tool at a console on a network you trust.

## Usage

### Read

```sh
unifi clients                         # connected clients
unifi clients --where network=IoT     # filter: key=substring[,key=substring]
unifi devices                         # gateway, switches, APs
unifi networks | wlans | portfwd | routes
unifi fw-policies | fw-zones | fw-groups
unifi dns-records | traffic-rules
unifi health | sysinfo
unifi settings                        # list setting sections
unifi settings mgmt                   # one section as JSON
unifi wlans --json                    # raw JSON instead of a table
unifi clients --fields hostname,ip,mac
```

### Logs

```sh
unifi logs                            # system log, last 24h
unifi logs device-alert --hours 72    # also: critical, client-alert, admin-activity,
                                      #       update-alert, threat-alert
unifi logs admin-activity             # who changed what, with old -> new values
unifi logs --where event=ROAM --limit 20
```

### Any endpoint

```sh
unifi get net:stat/sta                # /proxy/network/api/s/<site>/stat/sta
unifi get v2:firewall-policies        # /proxy/network/v2/api/site/<site>/firewall-policies
unifi get int:sites                   # /proxy/network/integration/v1/sites (official API)
unifi get /api/system                 # raw path
```

### Change (dry run unless `--yes`)

```sh
# merge fields into one object, show "old -> new", PUT it
unifi patch net:rest/wlanconf/<id> '{"enabled": false}'
unifi patch net:rest/wlanconf/<id> '{"enabled": false}' --yes

# v2 endpoints expect the whole object
unifi patch v2:firewall-policies/<id> '{"enabled": false}' --full --yes

# a site setting section
unifi set ntp '{"ntp_server_1": "pool.ntp.org"}' --yes

# raw writes; the body can be JSON, @file.json or - for stdin
unifi post net:rest/portforward @pf.json --yes
unifi delete net:rest/portforward/<id> --yes

# device / client commands
unifi cmd devmgr restart aa:bb:cc:dd:ee:ff --yes
unifi cmd stamgr kick-sta aa:bb:cc:dd:ee:ff --yes
unifi cmd stamgr block-sta aa:bb:cc:dd:ee:ff --yes
```

### Backup / diff

```sh
unifi backup                 # ./backups/<timestamp>/*.json
diff -r backups/A backups/B  # what changed between two snapshots
```

Take a backup before any change. The JSON includes things like Wi-Fi passphrases,
so keep backups private. `backups/` is git-ignored.

## Using it with an AI agent

The tool is designed so an agent can explore freely and change things only with a
human in the loop:

- read commands have no side effects;
- writes print the exact request and stop unless `--yes` is passed, so the agent can
  show you the dry run and wait for approval;
- `unifi backup` before and after a change gives an auditable diff.

## Notes

- The classic API (`net:`) and the v2 API (`v2:`) are undocumented internal APIs of
  the Network application. Paths and fields may change between firmware versions.
  The official Integration API (`int:`) is stable but limited.
- With username/password auth, the session token is cached in
  `~/.config/unifi/session.json` (mode `600`) for an hour.

## License

MIT
