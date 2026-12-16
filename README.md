# Poll Watch

Every current U.S. national poll, ranked by reliability, and what they add up to.
GitHub checks for new polls every 15 minutes and republishes the site by itself.

## Put it online (no installs, about 10 minutes)

1. **Make a repository.** On github.com, click **+ → New repository**. Name it `poll-watch`, choose **Public**, and click **Create repository**.
2. **Upload the files.** On the new repo page, click **uploading an existing file**. Drag in all 10 files from this folder. Click **Commit changes**.
3. **Add the auto-update.** Click **Add file → Create new file**. For the name, type exactly `.github/workflows/update.yml` (the slashes make folders). Open `workflow-update.yml`, copy everything in it, paste it into the editor, and click **Commit changes**.
4. **Let it save data.** Go to **Settings → Actions → General**. Under **Workflow permissions**, pick **Read and write permissions** and click **Save**.
5. **Turn on the website.** Go to **Settings → Pages**. Under **Source**, pick **Deploy from a branch**, branch **main**, folder **/ (root)**, and click **Save**. After a minute or two your site is at `https://YOUR-USERNAME.github.io/poll-watch/`.
6. **Start it now.** Go to the **Actions** tab, click **Find new polls**, then **Run workflow**. After that it runs every 15 minutes on its own.

## What runs where

- `index.html`: the whole website. It reloads the data every 5 minutes while it's open.
- `polls.json`, `results.json`, `topics.json`, `news.json`, `status.json`: the data. The scraper adds new polls here.
- `scrape.py`: reads Wikipedia, RealClearPolling and PollCheck poll tables, plus Google News headlines.
- `.github/workflows/update.yml`: tells GitHub to run the scraper every 15 minutes and save what it finds.

## Good to know

- GitHub sometimes starts scheduled runs a few minutes late.
- If a site blocks GitHub's servers or changes its layout, that source is skipped. The **Data and method** tab shows which sources worked on the last run.
- Polls added automatically come from poll tables, so their method details are "Not stated in source". They score lower and rank below polls checked at the pollster's own release.
- If GitHub ever pauses the schedule after a long quiet spell, open the Actions tab and click **Enable workflow**.
