# What you need to set up

Everything below is free. I do the technical work; these are the steps only you can do,
because they need your own accounts.

## 1. GitHub (where the code lives and where the scheduled jobs run)
1. Create a free account at https://github.com if you don't have one.
2. Connect it to Claude: https://claude.ai/connect-github
3. Tell me, and I'll create a private repository and push the code.

## 2. Supabase (the permanent database)
1. Sign up at https://supabase.com (free tier: 500 MB database, enough for roughly a year of UK notices).
   A paid plan ($25/month) is needed later for the full multi-year history and document archive.
2. Click "New project". Name it `procurement-alpha`, choose region **London (eu-west-2)**, and set a strong
   database password. Save that password in your password manager.
3. When the project is ready, click **Connect** (top of the page) and copy the
   **Session pooler** connection string. It looks like
   `postgresql://postgres.xxxx:[YOUR-PASSWORD]@aws-0-eu-west-2.pooler.supabase.com:5432/postgres`.
4. Do not paste the password into the chat. Instead, add it as a secret in GitHub
   (Repository > Settings > Secrets and variables > Actions > New repository secret, name `DATABASE_URL`).
   I'll walk you through this when the repository exists.

## 3. Companies House API key (ownership chains: which listed group owns which supplier)
1. Register at https://developer.company-information.service.gov.uk/ (sign in with a GOV.UK account).
2. Choose "Your applications" > "Create an application". Name: Procurement Alpha. Environment: **Live**.
3. Add a key of type **REST**. Copy the key.
4. Store it as a GitHub secret named `COMPANIES_HOUSE_API_KEY`.
Free. Rate limit is 600 requests per 5 minutes, which the pipeline respects.

## 4. Anthropic API key (later phase: reading specifications and drafting alerts)
1. https://console.anthropic.com > API keys > Create key. Pay-as-you-go; I'll set spending limits.
2. Store as `ANTHROPIC_API_KEY`. Not needed until phase 3.

## Later, for US/EU sources
- **SAM.gov**: free API key from a SAM.gov account (Account details > API key). Needed for US opportunities.
- **USAspending** and **TED**: no key needed.

## Data that needs a paid licence (decide later)
- **Share prices and market capitalisation history** for backtesting: free sources (e.g. end-of-day
  prices from exchange websites) are not licensed for systematic storage. Realistic options:
  EODHD (~£20/month), Tiingo, or Refinitiv/Bloomberg if you have institutional access.
- **Broker earnings forecasts** ("is it already in consensus?"): only via commercial data
  (e.g. FactSet, LSEG I/B/E/S, S&P Capital IQ). Without it, the platform can compare procurement
  wins against reported revenue only.
- **Delisted companies' price history** (needed to avoid survivorship bias): same vendors as above.
