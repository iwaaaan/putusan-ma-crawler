from airflow.decorators import dag
from airflow.operators.bash import BashOperator
from pendulum import datetime


@dag(
    schedule=None,
    start_date=datetime(2026, 6, 1),
    catchup=False,
    tags=["putusan", "pengadilan-agama", "local"],
)
def pa_local_pipeline():
    crawl_filter_metadata = BashOperator(
        task_id="crawl_filter_metadata",
        bash_command=(
            "cd ${PUTUSAN_PROJECT_DIR:-/app} && "
            "python -m api.pa_pipeline "
            "--limit ${PA_PIPELINE_LIMIT:-50} "
            "--max-sources ${PA_PIPELINE_MAX_SOURCES:-5} "
            "--max-pages ${PA_PIPELINE_MAX_PAGES:-1} "
            "--source-strategy ${PA_PIPELINE_SOURCE_STRATEGY:-sorted} "
            "--delay ${PA_PIPELINE_DELAY:-1} "
            "${PA_PIPELINE_RESUME:+--resume} "
            "${PUTUSAN_CDP_ENDPOINT:+--cdp-endpoint ${PUTUSAN_CDP_ENDPOINT}}"
        ),
    )

    crawl_filter_metadata


pa_local_pipeline_instance = pa_local_pipeline()
