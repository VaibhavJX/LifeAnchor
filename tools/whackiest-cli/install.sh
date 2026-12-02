#!/bin/sh
set -eu
PACKAGE_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
python3 -m pip install "$PACKAGE_DIR"
whackiest init
