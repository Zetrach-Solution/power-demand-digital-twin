-- canonical.source_catalog under the name its readers use: the seed source_catalog as the prod target loads it, column for column, in the order its
-- readers have always had. dbt builds this view in canonical and owns it (_reader_views__models.yml: schema, alias, contract, grants).
select source_id, kind, title, publisher, doc_date, url, local_path, note
from {{ ref('source_catalog') }}
