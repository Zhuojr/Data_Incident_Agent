select
    category,
    count(distinct order_id)    as order_cnt,
    round(sum(line_revenue), 2) as revenue
from {{ ref('fct_order_lines') }}
where order_status in ('paid', 'completed')
group by category
-- 类目收入