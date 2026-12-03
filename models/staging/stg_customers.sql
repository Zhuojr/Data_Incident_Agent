select
    customer_id,
    trim(customer_name) as customer_name,
    trim(city)          as city,
    province,
    customer_level,
    signup_date
from raw_customers