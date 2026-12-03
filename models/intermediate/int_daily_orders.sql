select
    order_date,
    count(*)                    as order_cnt,
    count(distinct customer_id) as buyer_cnt
from {{ ref('stg_orders') }}
where order_status in ('paid', 'completed', 'refunded')
group by order_date