import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parent


def suite():
    return unittest.TestLoader().discover(str(ROOT / "tests"))


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    result = unittest.TextTestRunner(verbosity=2).run(suite())
    sys.exit(not result.wasSuccessful())
