module.exports=async (page,fixture,calls=[])=>{
 page.setDefaultTimeout(4000);
 await page.route('**/api/**',route=>{
  const req=route.request(),url=new URL(req.url()),path=url.pathname;
  calls.push(path);
  const {campaigns,...meta}=fixture;
  let json={ok:true};
  if(path==='/api/data')json={...meta,campaign_ids:campaigns.map(c=>c.id)};
  if(path==='/api/batch'||path==='/api/overview')json=campaigns.filter(c=>url.searchParams.getAll('id').includes(c.id));
  if(path==='/api/preferences')fixture.preferences=req.postDataJSON();
  return route.fulfill({json})
 })
}
