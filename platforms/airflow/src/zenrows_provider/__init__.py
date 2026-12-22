"""The Zenrows provider for Apache Airflow.

Importing this module must stay cheap: provider discovery imports the package
before it imports anything else, so nothing here may import Airflow.
"""

from __future__ import annotations

__version__ = "{{version}}"  # x-release-please-version

__all__ = ["__version__"]
