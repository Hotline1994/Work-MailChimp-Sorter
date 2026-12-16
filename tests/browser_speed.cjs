const {chromium}=require('playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({executablePath:'/usr/bin/chromium',args:['--no-sandbox']});
 try{
  const page=await browser.newPage(),errors=[],calls=[];
  page.on('pageerror',e=>errors.push(e.message));
  const make=(id,sent,n)=>({id,title:id,sent,people:[],audience:'Test',audience_id:'t',report:{clicks:{clicks_total:n}}});
  const campaigns=[make('past','2026-05-03T03:00:00Z',9),make('recent','2026-05-03T14:00:00+08:00',1),make('middle','2026-05-03T04:00:00Z',2)];
  const fixture={campaigns,revisions:{past:'1',middle:'2',recent:'3'},preferences:{sort:'sent'},state:{running:false,elapsed:4.2,completed:3,total:3,requests:12,endpoints:{reports:[3,2.2]}},templates:[],connected:true};
  await require('./fixture.cjs')(page,fixture,calls);
  await page.goto(process.env.APP_URL);
  await page.waitForSelector('#campaigns button');
  const order=()=>page.locator('#campaigns button').evaluateAll(bs=>bs.map(b=>b.dataset.id));
  assert.deepEqual(await order(),['recent','middle','past']);
  assert.match(await page.innerText('#orderBadge'),/Newest/);
  assert.match(await page.innerText('#timingLine'),/12 API requests/);
  await page.selectOption('#sort','clicks');
  assert.deepEqual(await order(),['past','middle','recent']);
  await page.selectOption('#sort','sent');
  await page.evaluate(()=>refresh());
  assert.equal(calls.filter(c=>c==='/api/overview').length,1);
  fixture.revisions.past='4';
  campaigns[0].sent='2026-05-04T00:00:00Z';
  let changed;
  page.on('request',request=>{if(request.url().includes('/api/overview?'))changed=new URL(request.url()).searchParams.getAll('id')});
  await page.evaluate(()=>refresh());
  assert.deepEqual(changed,['past']);
  assert.deepEqual(await order(),['past','recent','middle']);
  assert.deepEqual(errors,[]);
  console.log('PASS: newest-first, click sorting, activity metrics, incremental refresh');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)});
