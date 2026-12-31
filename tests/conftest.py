"""No test may read or change the settings of the Keepalong that is installed on this Mac."""
import os
import tempfile

os.environ["KEEPALONG_HOME"] = tempfile.mkdtemp(prefix="keepalong-test-")  # before anything imports keepalong.config
