select
    o.order_id,
    o.customer_id,
    c.customer_name,
    c.city,
    c.province,
    c.customer_level,
    o.order_date,
    o.order_status,
    o.channel
from {{ ref('stg_orders') }} o
left join {{ ref('stg_customers') }} c
       on o.customer_id = c.customer_id