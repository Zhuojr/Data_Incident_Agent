--客户历史下单
select
    c.customer_id,
    c.customer_name,
    c.city,
    c.province,
    c.customer_level,
    c.signup_date,
    count(o.order_id) as order_cnt
from {{ref('stg_customers')}} c
left join {{ref('int_customer_orders')}} o
on c.customer_id = o.customer_id
group by c.customer_id, c.customer_name, c.city, c.province,c.customer_level, c.signup_date