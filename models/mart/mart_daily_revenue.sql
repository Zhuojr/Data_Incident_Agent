select
    d.order_date,
    max(d.order_cnt)              as order_cnt,
    max(d.buyer_cnt)              as buyer_cnt,
    round(sum(f.line_revenue), 2) as revenue
from {{ ref('int_daily_orders') }} d
left join {{ ref('fct_order_lines') }} f
       on d.order_date = f.order_date
where f.order_status in ('paid', 'completed')
group by d.order_date

---order_cnt 来自 d（日粒度），revenue 来自 f（行粒度），
--join 之后行数被放大，所以 order_cnt 必须用 max() 而不是 sum()——否则订单数会被重复计算成 3 倍。
