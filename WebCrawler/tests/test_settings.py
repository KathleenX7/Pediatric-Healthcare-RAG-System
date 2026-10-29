from scrapy.settings import Settings


def test_project_obeys_robots_txt():
    settings = Settings()
    settings.setmodule("pediatric_crawler.settings")

    assert settings.getbool("ROBOTSTXT_OBEY") is True