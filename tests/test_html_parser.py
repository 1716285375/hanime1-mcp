from hanime_agent.scraper.html_parser import parse_video_cards


def test_parse_video_cards_from_home_layout():
    html = """
    <div class="video-item-container" title="[TDonTran] Sanae Aimation">
      <div class="horizontal-card">
        <a href="https://hanime1.me/watch?v=406271" class="video-link">
          <div class="thumb-container">
            <img class="main-thumb" src="https://vdownload.hembed.com/image/thumbnail/406271l.jpg">
            <div class="duration">01:03</div>
            <div class="stats-container">
              <div class="stat-item"><i class="material-icons">thumb_up</i> 86%</div>
              <div class="stat-item">5万次</div>
            </div>
          </div>
          <div class="title">Sanae Aimation</div>
        </a>
        <div class="subtitle">
          <a href="https://hanime1.me/search?query=TDonTran">TDonTran • 12小時前</a>
        </div>
      </div>
    </div>
    """

    videos = parse_video_cards(html, "https://hanime1.me")

    assert len(videos) == 1
    assert videos[0].id == "406271"
    assert videos[0].title == "Sanae Aimation"
    assert videos[0].creator == "TDonTran"
    assert videos[0].duration == "01:03"
    assert videos[0].like_rate_text == "86%"
    assert videos[0].views_text == "5万次"


def test_parse_video_cards_from_legacy_search_layout():
    html = """
    <div class="search-pagination"></div>
    <a style="text-decoration: none;" href="https://hanime1.me/watch?v=406153">
      <div class="home-rows-videos-div search-videos hover-lighter">
        <div class="video-card-inner">
          <img loading="lazy" src="https://vdownload.hembed.com/image/cover/405565.jpg">
          <div class="home-rows-videos-title">這樣高大的女孩子你喜歡嗎？ 5</div>
        </div>
      </div>
    </a>
    """

    videos = parse_video_cards(html, "https://hanime1.me")

    assert len(videos) == 1
    assert videos[0].id == "406153"
    assert videos[0].title == "這樣高大的女孩子你喜歡嗎？ 5"
    assert videos[0].thumbnail_url.endswith("/405565.jpg")


def test_parse_video_cards_ignores_watch_page_related_cards():
    html = """
    <video id="player">
      <source src="https://vdownload.hembed.com/405847-sc-1080p.mp4" size="1080">
    </video>
    <div class="related-watch-wrap">
      <a href="https://hanime1.me/watch?v=115129">
        <div class="home-rows-videos-div related-video-margin-bottom hover-lighter">
          <div class="home-rows-videos-title">輕浮・雌性・日常 1</div>
        </div>
      </a>
    </div>
    """

    assert parse_video_cards(html, "https://hanime1.me") == []
