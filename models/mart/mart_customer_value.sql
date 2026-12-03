select
    c.customer_id,
    c.city,
    c.customer_level,
    c.order_cnt,
    round(coalesce(sum(f.line_revenue), 0), 2) as lifetime_revenue
from {{ ref('dim_customers') }} c
left join {{ ref('fct_order_lines') }} f
       on c.customer_id = f.customer_id
group by c.customer_id, c.city, c.customer_level, c.order_cnt
-- 客户价值：历史累计收入 + 订单数