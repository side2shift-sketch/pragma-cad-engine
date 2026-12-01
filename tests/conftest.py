import sys
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
TEST_STEP = FIXTURES_DIR / "cnc_drilled_inspection.step"
TEST_CUBE_STEP = FIXTURES_DIR / "cnc_test_cube.step"
TEST_STL = Path(
    r"C:\Freelancing\Websites\Pragma\Content\pragma_test_washer_40x10x8mm.stl"
)
