# KOTU ReturnDesk — Candidate Kit

Read the assignment brief first. This kit contains what you need to build against.

| File | What it is |
|---|---|
| `API_CONTRACT.md` | The API your backend must implement, exactly. |
| `mocks/mock_server.py` | Mock iThink, ShipDelight and Razorpay. Python 3.10+, no dependencies. |
| `public_tests/` | 5 public smoke tests from the acceptance suite. |

## 1. Run the mock services
```bash
python3 mocks/mock_server.py --port 9100
```
Inventory, courier rates and failure modes are configurable. See the docstring at the top of the file.
While developing, try `curl -X POST localhost:9100/__control/config -d '{"couriers":{"ithink":{"mode":"slow"}}}'`
to see how your app behaves when a courier hangs.

## 2. Point your app at them
```env
APP_ENV=test
SHOPIFY_WEBHOOK_SECRET=kotu_test_secret
COURIER_ITHINK_URL=http://localhost:9100/ithink
COURIER_SHIPDELIGHT_URL=http://localhost:9100/shipdelight
RAZORPAY_API_URL=http://localhost:9100/razorpay
```
If your app runs in Docker and the mocks run on your machine, use `host.docker.internal` instead of `localhost`.

## 3. Run the public smoke tests
```bash
cd public_tests
pip install -r requirements.txt
CANDIDATE_URL=http://localhost:8000 MOCK_URL=http://localhost:9100 pytest -q
```

Passing all 5 means your wiring is right. **It does not mean you will pass the full suite.** We will run about 60 more tests
covering edge cases, security, concurrency and integration failures, all derived from `API_CONTRACT.md`.
Read every line of it.
