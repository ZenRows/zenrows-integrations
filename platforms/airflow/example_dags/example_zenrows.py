"""One DAG per Zenrows product, parameterized so it runs with no editing.

Every template here is a dotted expression. A bare macro such as the one for the
logical date is undefined in a manual run of an unscheduled DAG, where there is
no logical date, and the task would fail while its templates render rather than
in execute().
"""

from __future__ import annotations

import datetime

from airflow.sdk import DAG, Param

from zenrows_provider.operators.batch import ZenrowsBatchOperator
from zenrows_provider.operators.crawl import ZenrowsCrawlOperator
from zenrows_provider.operators.extract import ZenrowsExtractOperator
from zenrows_provider.operators.fetch import ZenrowsFetchOperator

START = datetime.datetime(2026, 1, 1)
TAGS = ["zenrows"]

with DAG(
    dag_id="zenrows_fetch_example",
    schedule=None,
    start_date=START,
    catchup=False,
    tags=TAGS,
    params={"url": Param("https://www.scrapingcourse.com/ecommerce/", type="string")},
    doc_md=__doc__,
):
    ZenrowsFetchOperator(
        task_id="fetch_page",
        url="{{ params.url }}",
        js_render=True,
        response_type="markdown",
    )

with DAG(
    dag_id="zenrows_extract_example",
    schedule=None,
    start_date=START,
    catchup=False,
    tags=TAGS,
    params={"url": Param("https://www.scrapingcourse.com/ecommerce/", type="string")},
):
    ZenrowsExtractOperator(
        task_id="extract_fields",
        url="{{ params.url }}",
        extract="auto",
    )

with DAG(
    dag_id="zenrows_batch_example",
    schedule=None,
    start_date=START,
    catchup=False,
    tags=TAGS,
    params={
        "urls": Param(
            ["https://www.scrapingcourse.com/ecommerce/", "https://example.com/"],
            type="array",
        )
    },
):
    ZenrowsBatchOperator(
        task_id="scrape_many",
        urls="{{ params.urls | tojson }}",
        zenrows_params={"js_render": False},
        deferrable=True,
        poll_interval=15.0,
    )

with DAG(
    dag_id="zenrows_crawl_example",
    schedule=None,
    start_date=START,
    catchup=False,
    tags=TAGS,
    params={"url": Param("https://books.toscrape.com/", type="string")},
):
    crawl = ZenrowsCrawlOperator(
        task_id="crawl_site",
        url="{{ params.url }}",
        max_pages=25,
        max_items=100,
        deferrable=True,
        poll_interval=15.0,
    )
    scrape = ZenrowsBatchOperator(
        task_id="scrape_crawled_urls",
        # A crawl result row is a URL object, which is already a batch task.
        # tojson keeps the list a list once the template has rendered it to text.
        tasks="{{ ti.xcom_pull(task_ids='crawl_site')['results'] | tojson }}",
        zenrows_params={"js_render": False},
        deferrable=True,
        poll_interval=15.0,
    )
    crawl >> scrape
