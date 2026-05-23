# tonverk-link

Terminal UI for browsing Elektron Tonverk SD card projects.

## Run

```bash
python tonverk_link.py
```

Or install the package entrypoint:

```bash
pip install .
tonverk-link
```

## Launchers

- macOS: double-click [tonverk-link.command](./tonverk-link.command)
- macOS image mount: double-click [mount-tonverk-image.command](./mount-tonverk-image.command)
- macOS image unmount: double-click [unmount-tonverk-image.command](./unmount-tonverk-image.command)
- Windows: double-click `tonverk-link.bat`
- Linux terminal: run `./tonverk-link.sh`
- Linux desktop environments: use `tonverk-link.desktop` as a starter template

## Keys

- `Up` / `Down`: move selection
- `u`: user projects only
- `f`: factory projects only
- `a`: all projects
- `n`: sort by name
- `s`: sort by size
- `m`: sort by modified time
- `k`: sort by type
- `t`: toggle ascending / descending
- `r`: rescan SD card
- `q`: quit
