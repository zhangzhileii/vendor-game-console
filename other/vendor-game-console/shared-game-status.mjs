// 工作台保留本机归档和转换证据。中继只同步列表状态、抓取历史标记和写入版本。
export function createSharedGameStatus(remote) {
  let publishing=null, issue='';
  function rowFor(gameId,game,state) {
    const old=state.gameStatuses.get(gameId);
    return {kind:'observe',gameId,auto:game.autoStatus,manual:old ? null : game.manualStatus,
      captured:!!game.hasCaptureHistory,passedJob:game.canComplete ? game.conversion?.jobId : null,
      rev:old?.rev || 0,claimRev:state.claims.get(gameId)?.rev || 0};
  }
  async function publish(games) {
    const state=remote.snapshot();
    if (publishing || !state.online || !state.statusSupported || !state.profile?.id || state.migration?.waiting) return;
    const rows=[];
    for (const [id,game] of Object.entries(games)) {
      if (!/^tes-\d+$/.test(id) || state.migration?.collisions[id]) continue;
      const old=state.gameStatuses.get(id), owner=state.claims.get(id)?.owner;
      if (owner && owner!==state.profile.id || !owner && old && old.writer!==state.profile.id) continue;
      if (game.autoStatus==='unseen' && !game.manualStatus && !game.hasCaptureHistory) continue;
      if (old && old.auto===game.autoStatus && (old.captured || !game.hasCaptureHistory)) continue;
      rows.push(rowFor(id,game,state));
      if (rows.length===32) break;
    }
    if (!rows.length) { issue=''; return; }
    publishing=remote.saveStatuses(rows);
    try { await publishing; issue=''; }
    catch (error) { issue=error.message; }
    finally { publishing=null; }
  }
  return {publish, async mark(input,game) {
    if (publishing) await publishing.catch(()=>{});
    if (!game || !['unseen','recording','not_entered','unmet','failed','success','completed','rework',null].includes(input.status))
      throw Object.assign(Error('游戏或状态无效。'),{statusCode:400});
    if (input.status==='completed' && !game.canComplete)
      throw Object.assign(Error('采集归档和正式转换尚未通过。'),{statusCode:409});
    const state=remote.snapshot(), row=rowFor(input.gameId,game,state);
    await remote.saveStatuses([{...row,kind:'mark',rev:input.statusRevision,claimRev:input.claimRevision,manual:input.status}]);
  }, overlay(data) {
    const state=remote.snapshot();
    if (issue && data.deviceQueue) data.deviceQueue.issue=[data.deviceQueue.issue,issue].filter(Boolean).join(' ');
    for (const [id,row] of state.gameStatuses || []) {
      const game=data.games[id];
      if (game) Object.assign(game,{autoStatus:row.auto,manualStatus:row.manual,status:row.manual || row.auto,
        hasCaptureHistory:!!row.captured || game.hasCaptureHistory,statusRevision:row.rev});
    }
    return data;
  }};
}
