from scrapy.crawler import CrawlerRunner
from scrapy.utils.project import get_project_settings
from twisted.internet import defer, reactor
from crawler.demo.spiders.scrape_list_putusan import PutusanPagination
from crawler.demo.spiders.scrape_page import PageInformationScrape

runner = CrawlerRunner(get_project_settings())

@defer.inlineCallbacks
def crawl():
    yield runner.crawl(PutusanPagination)
    yield runner.crawl(PageInformationScrape)
    reactor.stop()

crawl()
reactor.run()
