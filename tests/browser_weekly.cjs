const {chromium}=require('playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({executablePath:'/usr/bin/chromium',args:['--no-sandbox']});
 try {
 const page=await browser.newPage();
 const people=[['b@example.com','Bob',3],['a@example.com','Alice',3],['c@example.com','Carol',1]].map(([email,name,clicks])=>({email,name,first_name:name,clicks,links:1,latest:'2026-12-12T01:00:00Z',events:[{action:'click',url:'https://example.com',timestamp:'2026-12-12T01:00:00Z'}]}));
 const campaign={id:'1',title:'Normal structured notes',subject:'Notes',audience_id:'a',audience:'Clients',sent:'2026-12-12T01:00:00Z',report:{emails_sent:3},people,links:[]};
 const fixture={campaigns:[campaign,{...campaign,id:'2',title:'Older',sent:'2026-12-01T01:00:00Z'}],templates:[{name:'General',body:'General'},{name:'Template A',match:'structured note',body:'Hello {{first_name}}, {{campaign}}'}],state:{running:false},connected:false};
 const calls=[];
 await page.route('**/api/**',route=>{const path=new URL(route.request().url()).pathname;calls.push(path);return route.fulfill({json:path==='/api/data'?fixture:{ok:true}})});
 await page.goto(process.env.APP_URL);
 await page.waitForSelector('#campaigns button');
 assert.equal(await page.evaluate(()=>week('2026-12-13T15:59:59Z')),'2026-12-07 – 2026-12-11');
 assert.equal(await page.evaluate(()=>reportingDate('2026-12-13T15:59:59Z')),'2026-12-11');
 await page.selectOption('#reportWeek','2026-12-07 – 2026-12-11');
 assert.equal(await page.locator('#campaigns tr').count(),1);
 await page.locator('#campaigns button').click();
 await page.selectOption('#topMode','percent');await page.fill('#top','50');
 assert.equal(await page.locator('#people tr').count(),2);
 assert.match(await page.locator('#people tr').first().innerText(),/1. Alice/);
 await page.locator('#people button').first().click();
 assert.equal(await page.inputValue('#body'),'Hello Alice, Normal structured notes');
 assert.equal(await page.inputValue('#to'),'a@example.com');
 await page.evaluate(()=>{recipient.last_name='Tan';fillDraft()});
 assert.equal(await page.inputValue('#body'),'Hello Alice, Normal structured notes');
 await page.evaluate(()=>{recipient.first_name='  ';fillDraft()});
 assert.equal(await page.inputValue('#body'),'Hello Tan, Normal structured notes');
 await page.evaluate(()=>{recipient.last_name='';fillDraft()});
 assert.match(await page.inputValue('#body'), /\[Recipient name\]/);
 const dialogPromise=page.waitForEvent('dialog').then(async dialog=>{assert.match(dialog.message(),/recipient’s name/);await dialog.accept()});
 await page.click('#outlook');await dialogPromise;
 await page.locator('#draft button').last().click();
 await page.locator('#back').click();await page.locator('#connection summary').click();
 await page.fill('#key','synthetic-us1');await page.click('#connect');
 await page.waitForTimeout(500);assert(calls.includes('/api/key'));assert(calls.includes('/api/sync'));
 console.log('PASS: weekend week assignment, weekly selection, percentage ranking and ties, names, campaign template selection, automatic sync');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)});
