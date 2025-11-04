import random
import time
from typing import Any

from playwright.async_api import Page

from src.core.base_scraper import BaseScraper
from src.core.url_builder import URLBuilder
from src.utils.constants import ODDSPORTAL_BASE_URL


class OddsPortalScraper(BaseScraper):
    """
    Main class that manages the scraping workflow from OddsPortal.
    """

    async def start_playwright(
        self,
        headless: bool = True,
        browser_user_agent: str | None = None,
        browser_locale_timezone: str | None = None,
        browser_timezone_id: str | None = None,
        proxy: dict[str, str] | None = None,
    ):
        """
        Initializes Playwright using PlaywrightManager.
        """
        await self.playwright_manager.initialize(
            headless=headless,
            user_agent=browser_user_agent,
            locale=browser_locale_timezone,
            timezone_id=browser_timezone_id,
            proxy=proxy,
        )

    async def stop_playwright(self):
        """Stops Playwright and cleans up resources."""
        await self.playwright_manager.cleanup()

    async def scrape_historic(
        self,
        sport: str,
        league: str,
        season: str,
        markets: list[str] | None = None,
        scrape_odds_history: bool = False,
        target_bookmaker: str | None = None,
        max_pages: int | None = None,
    ) -> list[dict[str, Any]]:
        """
        Scrapes historical odds data.
        """
        self.logger.critical("--- CONFIRMED: RUNNING THE LATEST VERSION OF THE SCRIPT ---")
        current_page = self.playwright_manager.page
        if not current_page:
            raise RuntimeError("Playwright has not been initialized. Call `start_playwright()` first.")

        base_url = URLBuilder.get_historic_matches_url(sport=sport, league=league, season=season)
        print(f"DEBUG: Attempting to scrape historic data from URL: {base_url}")
        self.logger.info(f"Starting historic scraping for {sport} - {league} - {season}")
        self.logger.info(f"Base URL: {base_url}")
        self.logger.info(f"Max pages parameter: {max_pages}")

        self.logger.info("Navigating to base URL...")
        try:
            await current_page.goto(base_url, timeout=60000, wait_until="domcontentloaded")
        except Exception as e:
            self.logger.error(f"Page navigation failed: {e}")
            return []

        await self._prepare_page_for_scraping(page=current_page)
        
        # --- START: NEW, MORE ROBUST WAITING LOGIC ---
        try:
            # Change the target: Wait for the first actual match row, which is a better signal of a loaded page.
            ready_selector = "div[class*='eventRow']"
            self.logger.info(f"Waiting for the first match row ('{ready_selector}') to be visible...")
            await current_page.wait_for_selector(ready_selector, state='visible', timeout=30000)
            self.logger.info("First match row is visible. Page content is ready.")
        except Exception as e:
            # If it fails, save a screenshot for debugging.
            screenshot_path = "debug_screenshot.png"
            await current_page.screenshot(path=screenshot_path)
            self.logger.error(f"The page content (first match row) was not found. The website might be blocking the request or its structure has changed.")
            self.logger.error(f"A screenshot has been saved to '{screenshot_path}' for debugging. Error: {e}")
            return []
        # --- END: NEW, MORE ROBUST WAITING LOGIC ---

        self.logger.info("Step 1: Analyzing pagination information...")
        pages_to_scrape = await self._get_pagination_info(page=current_page, max_pages=max_pages)

        self.logger.info("Step 2: Collecting match links from all pages...")
        all_links = await self._collect_match_links(base_url=base_url, pages_to_scrape=pages_to_scrape)

        self.logger.info("Step 3: Extracting odds from collected match links...")
        self.logger.info(f"Total unique matches to process: {len(all_links)}")

        return await self.extract_match_odds(
            sport=sport,
            match_links=all_links,
            markets=markets,
            scrape_odds_history=scrape_odds_history,
            target_bookmaker=target_bookmaker,
            preview_submarkets_only=self.preview_submarkets_only,
        )

    async def scrape_upcoming(
        self,
        sport: str,
        date: str,
        league: str | None = None,
        markets: list[str] | None = None,
        scrape_odds_history: bool = False,
        target_bookmaker: str | None = None,
    ) -> list[dict[str, Any]]:
        """
        Scrapes upcoming match odds.
        """
        current_page = self.playwright_manager.page
        if not current_page:
            raise RuntimeError("Playwright has not been initialized. Call `start_playwright()` first.")

        url = URLBuilder.get_upcoming_matches_url(sport=sport, date=date, league=league)
        self.logger.info(f"Fetching upcoming odds from {url}")

        await current_page.goto(url, timeout=30000, wait_until="networkidle")
        await self._prepare_page_for_scraping(page=current_page)

        self.logger.info("Scrolling page to load all upcoming matches...")
        await self.browser_helper.scroll_until_loaded(
            page=current_page,
            timeout=30,
            scroll_pause_time=2,
            max_scroll_attempts=3,
            content_check_selector="div[class*='eventRow']",
        )

        match_links = await self.extract_match_links(page=current_page)

        if not match_links:
            self.logger.warning("No match links found for upcoming matches.")
            return []

        return await self.extract_match_odds(
            sport=sport,
            match_links=match_links,
            markets=markets,
            scrape_odds_history=scrape_odds_history,
            target_bookmaker=target_bookmaker,
            preview_submarkets_only=self.preview_submarkets_only,
        )

    async def scrape_matches(
        self,
        match_links: list[str],
        sport: str,
        markets: list[str] | None = None,
        scrape_odds_history: bool = False,
        target_bookmaker: str | None = None,
    ) -> list[dict[str, Any]]:
        """
        Scrapes match odds from a list of specific match URLs.
        """
        current_page = self.playwright_manager.page
        if not current_page:
            raise RuntimeError("Playwright has not been initialized. Call `start_playwright()` first.")

        await current_page.goto(ODDSPORTAL_BASE_URL, timeout=30000, wait_until="networkidle")
        await self._prepare_page_for_scraping(page=current_page)
        return await self.extract_match_odds(
            sport=sport,
            match_links=match_links,
            markets=markets,
            scrape_odds_history=scrape_odds_history,
            target_bookmaker=target_bookmaker,
            concurrent_scraping_task=len(match_links),
            preview_submarkets_only=self.preview_submarkets_only,
        )

    async def _prepare_page_for_scraping(self, page: Page):
        """
        Prepares the Playwright page for scraping by setting odds format and dismissing banners.
        """
        await self.browser_helper.dismiss_cookie_banner(page=page)
        await self.set_odds_format(page=page)

    async def _get_pagination_info(self, page: Page, max_pages: int | None) -> list[int]:
        """
        Extracts pagination details from the page by first scrolling to trigger
        lazy-loaded elements and then waiting for the pagination links to appear.
        """
        self.logger.info("Analyzing pagination information...")

        try:
            self.logger.info("Starting robust scrolling to ensure all content, including pagination, is loaded...")
            event_row_selector = "div[class*='eventRow']"
            
            stable_checks = 0
            max_stable_checks = 3
            new_count = 0

            while stable_checks < max_stable_checks:
                current_count = await page.locator(event_row_selector).count()
                self.logger.info(f"Current match count: {current_count}. Scrolling down...")

                await page.press('body', 'End')
                await page.wait_for_timeout(4000)

                new_count = await page.locator(event_row_selector).count()

                if new_count == current_count:
                    stable_checks += 1
                    self.logger.info(f"Match count is stable at {new_count}. Check {stable_checks} of {max_stable_checks}.")
                else:
                    stable_checks = 0
                    self.logger.info(f"Loaded more matches. New count: {new_count}.")
            
            self.logger.info(f"Scrolling complete. Final match count: {new_count}. Now looking for pagination.")

            pagination_link_selector = "a.pagination-link"
            await page.wait_for_selector(pagination_link_selector, timeout=5000)
            self.logger.info("Pagination link(s) found.")

        except Exception:
            self.logger.warning("No pagination element found after robust scrolling. Assuming a single page.")
            return [1]

        pagination_links = await page.query_selector_all("a.pagination-link:not([rel='next'])")
        self.logger.info(f"Found {len(pagination_links)} pagination link elements.")

        total_pages = []
        for link in pagination_links:
            try:
                text = await link.inner_text()
                if text.isdigit():
                    page_num = int(text)
                    total_pages.append(page_num)
            except Exception as e:
                self.logger.warning(f"Could not parse a pagination link's text. Error: {e}")

        if not total_pages:
            self.logger.info("No numeric pagination links found, scraping only the current page.")
            return [1]

        total_pages = sorted(list(set(total_pages)))
        self.logger.info(f"Raw pagination pages found: {total_pages}")

        pages_to_scrape = self._fill_pagination_gaps(total_pages)

        if max_pages and max_pages > 0:
            pages_to_scrape = pages_to_scrape[:max_pages]
            self.logger.info(f"Limited to the first {max_pages} pages due to max_pages parameter.")
        else:
            self.logger.info(f"No page limit applied, will scrape all {len(pages_to_scrape)} pages.")

        self.logger.info(f"Final pages to scrape: {pages_to_scrape}")
        return pages_to_scrape

    def _fill_pagination_gaps(self, raw_pages: list[int]) -> list[int]:
        """
        Fills gaps in pagination when there are "..." between page numbers.
        """
        if len(raw_pages) <= 1:
            return raw_pages

        sorted_pages = sorted(raw_pages)
        max_page = max(sorted_pages)
        min_page = min(sorted_pages)

        if len(sorted_pages) == (max_page - min_page + 1):
             self.logger.info("No pagination gaps detected")
             return sorted_pages
        else:
            self.logger.warning(f"Detected pagination gaps! Filling gaps to create complete pagination from {min_page} to {max_page}")
            return list(range(min_page, max_page + 1))

    async def _collect_match_links(self, base_url: str, pages_to_scrape: list[int]) -> list[str]:
        """
        Collects match links from multiple pages using a robust scrolling method.
        """
        self.logger.info(f"Starting collection of match links from {len(pages_to_scrape)} pages")
        self.logger.info(f"Pages to process: {pages_to_scrape}")

        all_links = []
        successful_pages = 0
        failed_pages = 0
        event_row_selector = "div[class*='eventRow']"

        for i, page_number in enumerate(pages_to_scrape, 1):
            self.logger.info(f"Processing page {i}/{len(pages_to_scrape)}: {page_number}")
            tab = None

            try:
                tab = await self.playwright_manager.context.new_page()
                self.logger.debug(f"Created new tab for page {page_number}")

                page_url = f"{base_url}#/page/{page_number}"
                self.logger.info(f"Navigating to: {page_url}")
                await tab.goto(page_url, timeout=60000, wait_until="networkidle")
                
                self.logger.info(f"Waiting for initial matches to load on page {page_number}...")
                await tab.wait_for_selector(event_row_selector, state='visible', timeout=20000)

                self.logger.info(f"Starting robust scrolling on page {page_number} to load all matches...")
                
                stable_checks = 0
                max_stable_checks = 3
                new_count = 0

                while stable_checks < max_stable_checks:
                    current_count = await tab.locator(event_row_selector).count()
                    self.logger.info(f"Current match count: {current_count}. Scrolling down...")

                    await tab.press('body', 'End')
                    await tab.wait_for_timeout(4000)

                    new_count = await tab.locator(event_row_selector).count()

                    if new_count == current_count:
                        stable_checks += 1
                        self.logger.info(f"Match count is stable at {new_count}. Check {stable_checks} of {max_stable_checks}.")
                    else:
                        stable_checks = 0
                        self.logger.info(f"Loaded more matches. New count: {new_count}.")
                
                self.logger.info(f"Scrolling complete for page {page_number}. Final match count: {new_count}")

                self.logger.info(f"Extracting match links from page {page_number}...")
                links = await self.extract_match_links(page=tab)
                all_links.extend(links)
                successful_pages += 1
                self.logger.info(f"Extracted {len(links)} links from page {page_number}")

            except Exception as e:
                failed_pages += 1
                self.logger.error(f"Error processing page {page_number}: {e}")

            finally:
                if tab:
                    await tab.close()
                    self.logger.debug(f"Closed tab for page {page_number}")

        unique_links = list(set(all_links))
        self.logger.info("Collection Summary:")
        self.logger.info(f"   • Total pages processed: {len(pages_to_scrape)}")
        self.logger.info(f"   • Successful pages: {successful_pages}")
        self.logger.info(f"   • Failed pages: {failed_pages}")
        self.logger.info(f"   • Total links found: {len(all_links)}")
        self.logger.info(f"   • Unique links: {len(unique_links)}")

        if failed_pages > 0:
            self.logger.warning(f"{failed_pages} pages failed during link collection")

        return unique_links