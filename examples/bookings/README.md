# Bookings: an app without companies

Customers book a service, and admins of the app look after everything. It has the parts that Lovable and similar tools give to most apps: `profiles`, `user_roles`, `has_role()`, a trigger for new accounts, and row level security.

```sh
npx supabase@3 start
supabase-access-review review --open
```

In such an app the most important questions are whether somebody can see the bookings of others, and whether somebody can make themselves an admin. [`access.yaml`](access.yaml) asks both: `self` is the customer the row belongs to, and `add_with` on `user_roles` is a customer who asks for the role `admin`.
