import scrapy
import os
import sys
import re
import logging
import json
import datetime as datetime
sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
from demo.items import PutusanItem
from demo.utils.hash import cleanHashText
from demo.utils.etl.db import insertData

"""
Crawl tree-generated combination putusan MA (crawl_populate.json) and store it into list_putusan
"""
class PutusanPagination(scrapy.Spider):
    name = "scrape_list_putusan"
    allowed_domains = ["putusan3.mahkamahagung.go.id"]
    start_urls = []

    try:
        root_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
        crawl_file_path = os.path.join(root_dir, "crawl_populate.json")
        with open(crawl_file_path,'r') as f:
            data = json.loads(f.read())
            for outer in data:
                for inner in data[outer]:
                    deep = data[outer][inner]
                    if len(deep) > 0:
                        nested = list(map(lambda x:x["upload"] if "upload" in x else x,list(deep.values())))
                        res = [item for sublist in nested for item in sublist]
                        start_urls.extend(res)
    except FileNotFoundError as e:
        logging.warning(e)

    def start_requests(self):
        for url in self.start_urls:
            yield scrapy.Request(
                self.format_page_url(url, 1),
                callback=self.parse,
                cb_kwargs={"base_url": url, "current_page": 1},
            )

    def format_page_url(self, url, page):
        return url.replace(".html", f"/page/{page}.html")

    def parse(self, response, base_url, current_page):
        checktotalPage = response.css('.pagination.justify-content-center a::attr(href)').getall()
        if len(checktotalPage) < 1:
            last_page = 1
        else:
            last_page = int(checktotalPage[-1].split('/')[-1].split('.html')[0])

        posts = response.css('#tabs-1 #popular-post-list-sidebar .spost')
        for post in posts:
            item = PutusanItem()
            
            # Check if upload date is exists
            upload = 'Upload :' in post.css('.small:nth-child(2) strong::text').getall()      
            if upload:
                uploadText = post.css('.small:nth-child(2)').get().split("Upload :")[1]
                uploadDateMatch = re.search(r'\b\d{2}-\d{2}-\d{4}\b', uploadText)
                if uploadDateMatch:
                    # DD-MM-YYYY to YYYY-MM-DD
                    rawDate = datetime.datetime.strptime(uploadDateMatch.group(), "%d-%m-%Y")
                    formmatedDateUpload = rawDate.strftime("%Y-%m-%d")
                    item['upload'] = formmatedDateUpload

            title_elem = post.css('strong a')
            title_href = title_elem.css('::attr(href)').get()
            item['link_detail'] = response.urljoin(title_href)
            
            title_text = post.css('strong a::text').get()
            if title_text:
                parts = title_text.split("Nomor")
                item['nomor'] = parts[1].strip() if len(parts) > 1 else ''
                item['hash_id'] = cleanHashText(item['nomor'])

            info_text = post.css('div > div:nth-child(4)::text').get()
            if info_text:
                lines = info_text.strip().split('—')
                item['tanggal_putusan'] = lines[0].replace('Tanggal', '').strip()

            item["page"] = current_page
            item["scraped_at"] = datetime.datetime.now().strftime("%c")
            try:
                insertData(item, 'list_putusan', ['upload', 'link_detail', 'nomor','hash_id','page','scraped_at'])
            except Exception as e:
                logging.error(f"SQL Error: {str(e)}")
                raise Exception(f"Failed to insert data into database: {str(e)}")
            
            yield item

        if current_page < last_page:
            next_page = current_page + 1
            yield scrapy.Request(
                self.format_page_url(base_url, next_page),
                callback=self.parse,
                cb_kwargs={"base_url": base_url, "current_page": next_page},
            )
