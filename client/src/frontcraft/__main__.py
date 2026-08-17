"""Allow ``python -m frontcraft`` to launch the desktop client."""

from frontcraft.app import main


if __name__ == "__main__":
    raise SystemExit(main())
