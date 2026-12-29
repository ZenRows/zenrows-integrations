"""The two imports that moved while this provider's supported range was open.

Each tries the modern path first, so nothing here emits a deprecation warning on
a current Airflow. Both were measured against 3.1.0, 3.2.0 and 3.4.1 installed
with their own constraints files; no third shim is needed, which is why the
declared floor is 3.1.0 rather than 3.0.0.
"""

from __future__ import annotations

try:
    from airflow.sdk import conf
except ImportError:  # Airflow 3.1
    from airflow.configuration import conf

try:
    from airflow.sdk.exceptions import AirflowFailException, AirflowTaskTimeout
except ImportError:  # Airflow 3.1
    from airflow.exceptions import AirflowFailException, AirflowTaskTimeout

__all__ = ["AirflowFailException", "AirflowTaskTimeout", "conf"]
