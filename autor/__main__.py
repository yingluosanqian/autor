"""Allow `python -m autor`."""
import sys

from autor.cli import main

if __name__ == "__main__":
    sys.exit(main())
