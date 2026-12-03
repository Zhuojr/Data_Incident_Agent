select
     i.order_id,
     i.line_no,
     i.product_id,
     p.category,
     p.brand,
     i.quantity,
     i.unit_price,
     round(i.quantity * i.unit_price, 2) as line_revenue,
     round(i.quantity * p.cost_price, 2) as line_cost
from {{ref('stg_order_items')}} i
left join {{ref('stg_products')}} p
on i.product_id = p.product_id