select
    l.order_id,
    l.line_no,
    o.customer_id,
    o.city,
    o.province,
    o.channel,
    o.order_date,
    o.order_status,
    l.category,
    l.brand,
    l.quantity,
    l.line_revenue,
    l.line_cost
from {{ ref('int_order_lines') }} l
join {{ ref('int_customer_orders') }} o
  on l.order_id = o.order_id
 -- 明细事实表：一行 = 一个订单行，带上订单属性和客户地域