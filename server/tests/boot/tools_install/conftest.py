"""The tool installer against a local download server and a fake npm (see ``testkit/fakes/tools_install.py``),
and the install app that calls it (``testkit/fakes/install_app.py``)."""
from testkit.fakes.install_app import wizard  # noqa: F401  (fixture)
from testkit.fakes.tools_install import installer  # noqa: F401  (fixture)
