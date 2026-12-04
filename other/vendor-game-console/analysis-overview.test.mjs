import assert from 'node:assert/strict';
import test from 'node:test';
import {buildGameOverview} from './analysis-overview.mjs';

test('游戏总览保留成品与最新失败任务，并独立统计每张原票', () => {
  const fixture={
    catalog:[{id:'tes-48',brand:'PG'},{id:'tes-107',brand:'PG'},{id:'tes-40',brand:'PG'}],
    archive:{rows:[{game:'tes-48',name:'测试游戏 A',state:'partial',scopes:3,results:[
      {state:'check_capture'},{state:'recalculated'},{state:'changed'},
    ]},{game:'tes-107',name:'测试游戏 B',state:'needs_adapter',scopes:1,results:[{state:'needs_adapter'}]}]},
    conversion:{sourceIds:new Set(['tes-48','tes-107']),games:[{gameId:'tes-48',canQueue:false}],jobs:[
      {id:5,gameId:'tes-48',status:'success',canPublish:false,checks:{local_playable:'passed'}},
      {id:7,gameId:'tes-48',status:'failed'},
    ]},
  };
  const list=buildGameOverview(fixture);
  assert.deepEqual(list.summary,{total:3,archiveGames:2,unlisted:1,products:1,fullVerified:0});
  const detail=buildGameOverview({...fixture,gameId:'tes-48'});
  assert.equal(detail.product.id,5);
  assert.equal(detail.latest.id,7);
  assert.equal(detail.completedTickets,2);
  assert.equal(detail.archive.results.length,3);
  assert.match(list.games.find(game=>game.gameId==='tes-107').conversionEntry,/回合目标/);
  assert.equal(buildGameOverview({...fixture,gameId:'tes-404'}),null);
});
