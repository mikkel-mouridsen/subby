from __future__ import annotations

import sys


def main() -> int:
    from .app import SubbyApp

    return SubbyApp().run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
