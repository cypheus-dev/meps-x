# Security policy

* No secret is ever needed in the repository: the X bearer token is read from `X_BEARER_TOKEN`
  and the xAI coder key from `XAI_API_KEY` (environment or git-ignored `.env`).
* If you find a committed secret or a data leak, please use a private GitHub Security Advisory rather than a
  public issue. Do not paste tokens, `.env` files, API responses or collected posts into issues.
* The tool only talks to the HTTPS endpoints you configure (EP Open Data, the X API, and `api.x.ai` when you run the coder).
* Contact: blazjus@gmail.com
