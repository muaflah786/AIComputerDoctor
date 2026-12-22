"""Console entry point of the USB Recovery Doctor (AIComputerDoctorPE.exe, started by Windows PE)."""
import sys

from aicd.rescue.menu import main

if __name__ == "__main__":
    sys.exit(main())
