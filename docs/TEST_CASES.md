# QA test cases

1. Complete a cash checkout with two products; confirm Sale, Payment, and negative StockMovement are created.
2. Attempt checkout above available stock; expect HTTP 400 and unchanged inventory.
3. Create a purchase; confirm stock increases and purchase movement is recorded.
4. Return a sale item twice; first succeeds, second over the remaining quantity returns HTTP 400.
5. Authenticate as cashier and patch settings or adjust stock; expect HTTP 403.
6. Submit a sale with mismatched payment total; expect HTTP 400 and no sale.
7. Restart server and verify products, customers, and sales remain in SQLite.
