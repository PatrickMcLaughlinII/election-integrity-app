"""Allow 'python -m eia <command>'."""
import sys

from .cli import main

sys.exit(main())
