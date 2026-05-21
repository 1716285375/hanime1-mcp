from bs4 import BeautifulSoup

from hanime_agent.config import get_settings
from hanime_agent.scraper.hanime import HanimeScraper


def test_extract_resolutions_from_watch_html():
    scraper = HanimeScraper(get_settings())
    html = """
    <html>
      <head>
        <meta property="og:title" content="Sample Title - Hanime1.me">
        <meta property="og:image" content="https://example.test/thumb.jpg">
        <meta name="keywords" content="JK, 1080p, 中文字幕">
      </head>
      <body>
        <video poster="https://example.test/poster.jpg" src="https://vdownload.hembed.com/1-720p.mp4">
          <source src="https://vdownload.hembed.com/1-720p.mp4" size="720">
          <source src="https://vdownload.hembed.com/1-1080p.mp4" size="1080">
        </video>
        <a class="single-video-tag">中文字幕 (12)</a>
      </body>
    </html>
    """

    details = scraper._extract_resolutions_from_soup(BeautifulSoup(html, "html.parser"))

    assert details["1080p"] == "https://vdownload.hembed.com/1-1080p.mp4"
    assert details["720p"] == "https://vdownload.hembed.com/1-720p.mp4"


def test_extract_download_page_sources():
    scraper = HanimeScraper(get_settings())
    html = """
    <table class="download-table">
      <tr>
        <td>全高清畫質 (1080p)</td>
        <td><a data-url="https://vdownload.hembed.com/1-1080p.mp4">下載</a></td>
      </tr>
      <tr>
        <td>高清畫質 (720p)</td>
        <td><a data-url="https://vdownload.hembed.com/1-720p.mp4">下載</a></td>
      </tr>
    </table>
    """

    sources = scraper._extract_download_sources(html)

    assert sources == {
        "1080p": "https://vdownload.hembed.com/1-1080p.mp4",
        "720p": "https://vdownload.hembed.com/1-720p.mp4",
    }
