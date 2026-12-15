// Requires Playwright, Chromium and a running app supplied through APP_URL.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||'/usr/bin/chromium',args:['--no-sandbox']});
 const page=await browser.newPage({viewport:{width:1440,height:1100}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 const make=(i)=>({id:String(i),title:'Campaign '+i,audience_id:'external',audience:'External',sent:'2026-12-11T01:00:00Z',synced:'2026-12-14T00:00:00Z',report:{emails_sent:100,opens:{unique_opens:40},clicks:{unique_subscriber_clicks:10,clicks_total:2}},links:[{url:'https://example.com/offer',total_clicks:2,unique_clicks:1}],people:[{email:'reader@example.com',clicks:2,links:1,latest:'2026-12-13T18:00:00Z',excluded:false,events:[{action:'click',timestamp:'2026-12-12T02:00:00Z',url:'https://example.com/offer'},{action:'click',timestamp:'2026-12-13T18:00:00Z',url:'https://example.com/offer'}]}]});
 const fixture={campaigns:Array.from({length:12},(_,i)=>make(i)),templates:[{name:'Follow up',body:'Hello {{campaign}}'}],preferences:{audience:'external',sort:'sent',pageSize:'10',search:''},connected:true,state:{running:false,total:12,completed:11,failed:1,failures:['Campaign x: Connection timeout'],active:[],finished_at:'2026-12-14T01:00:00Z',message:'Incomplete'}};
 await page.route('**/api/data',r=>r.fulfill({json:fixture}));
 await page.route('**/api/preferences',async r=>{fixture.preferences=r.request().postDataJSON();await r.fulfill({json:{ok:true}})});
 await page.goto(process.env.APP_URL);await page.waitForSelector('#campaigns button');
 assert.equal(await page.locator('#campaigns tr').count(),10);await page.locator('#nextPage').click();assert.equal(await page.locator('#campaigns tr').count(),2);
 const model=await page.evaluate(()=>analyticsModel(data.campaigns));assert.equal(model.heat[2][4],12);assert.equal(model.heat[0][0],12);assert.equal(Object.values(model.cohorts)[0].delivered,1200);
 await page.click('#navAnalytics');await page.locator('#rateRows button').click();assert.match(await page.locator('#rateDetails').innerText(),/1200 delivered, 480 unique opens and 120 unique clickers/);
 await page.locator('[data-band="2"][data-day="4"]').click();assert.match(await page.locator('#heatDetails').innerText(),/Campaign 0: 1 clicks/);
 assert.match(await page.locator('#syncProgress').innerText(),/11 saved/);
 await page.click('#navCampaigns');await page.locator('#search').fill('Campaign 1');await page.waitForTimeout(400);await page.reload();await page.waitForSelector('#campaigns button');assert.equal(await page.locator('#search').inputValue(),'Campaign 1');assert.equal(await page.locator('#campaigns tr').count(),3);
 await page.locator('#campaigns button').first().click();await page.locator('#people button').first().click();assert.match(await page.locator('#contactActivity').innerText(),/example.com\/offer/);await page.locator('#body').fill('My edited follow-up');await page.waitForTimeout(700);assert.equal(await page.locator('#body').inputValue(),'My edited follow-up');await page.locator('#draft button').last().click();await page.locator('#back').click();await page.locator('#search').fill('');
 await page.screenshot({path:'/tmp/campaign-features.png',fullPage:true});await page.setViewportSize({width:390,height:844});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);assert.deepEqual(errors,[]);
 await browser.close();console.log('PASS: pagination, weighted cohorts, SG weekend/UTC boundaries, heatmap drilldown, progress, persisted filters, editable contact panel, responsive layout');
})().catch(e=>{console.error(e);process.exit(1)});
