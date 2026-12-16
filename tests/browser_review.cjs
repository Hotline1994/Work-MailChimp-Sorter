const {chromium}=require('playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({executablePath:'/usr/bin/chromium',args:['--no-sandbox']});
 try{
  const page=await browser.newPage(),errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  const campaign={title:'Market commentary',id:'a',sent:'2026-03-01T10:00:00Z',audience:'Example',audience_id:'a',people:[],report:{emails_sent:20,opens:{unique_opens:10},clicks:{unique_subscriber_clicks:4}}};
  await require('./fixture.cjs')(page,{campaigns:[campaign],state:{running:false},templates:[],connected:true});
  await page.route('**/api/check',r=>r.fulfill({json:{Report:'OK'}}));
  await page.route('**/api/review',r=>r.fulfill({json:{readers:[['Active','Example','Case','case@example.com',1,1,3,2,'']],links:[],trends:[['Domain','example.com',1,1,1,100,100]]}}));
  await page.goto(process.env.APP_URL);
  await page.waitForSelector('#campaigns button');
  await page.click('#navAnalytics');
  assert.match(await page.innerText('#performance'),/Commentary.*20.0%/s);
  await page.click('#review');
  await page.waitForSelector('#reviewBody td');
  assert.match(await page.innerText('#reviewBody'),/case@example.com/);
  await page.selectOption('#dimension','Domain');
  assert.match(await page.innerText('#reviewBody'),/example.com/);
  await page.click('#navConnection');
  await page.click('#apiTest');
  await page.getByText('Report — OK').waitFor();
  assert.deepEqual(errors,[]);
  console.log('PASS: performance, review, domains and diagnostic');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)});
