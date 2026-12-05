# -*- coding: utf-8 -*-
"""依赖图：上游变更只失效下游，不动无关工件。

这是产品的核心差异化：改一处，只重算受影响的。
配乐不依赖口播稿，所以改口播稿时它保持已定。
"""
from .artifact import CONFIRMED, REVIEWING, STALE

DOWNSTREAM_INVALIDATED = "stale"


class DependencyGraph:
    def __init__(self, artifacts):
        # artifacts: {id: Artifact}
        self.artifacts = artifacts

    def downstream(self, root_id):
        """root 的全部传递下游（含直接），不含 root 自身。"""
        out, queue, seen = [], [root_id], {root_id}
        while queue:
            cur = queue.pop(0)
            for aid, art in self.artifacts.items():
                if cur in art.deps and aid not in seen:
                    seen.add(aid)
                    out.append(aid)
                    queue.append(aid)
        return out

    def direct_upstream(self, aid):
        return list(self.artifacts[aid].deps)

    def invalidate(self, root_id, log=None):
        """root 变更 → 全部传递下游转 stale。返回失效清单。"""
        affected = self.downstream(root_id)
        for aid in affected:
            art = self.artifacts[aid]
            if art.status in (CONFIRMED, REVIEWING):
                art.mark_stale()
                if log is not None:
                    log.append("%s（%s）→ 需重算 · 上游变更"
                               % (aid, art.name))
        return affected

    def recalc(self, log=None):
        """把所有 stale 工件重算为 confirmed。返回重算清单。"""
        done = [aid for aid, a in self.artifacts.items()
                if a.status == STALE]
        for aid in done:
            self.artifacts[aid].recompute_done()
            if log is not None:
                log.append("%s（%s）→ 重算完成 → 已定"
                           % (aid, self.artifacts[aid].name))
        return done

    def any_unconfirmed(self):
        return any(
            a.status in (STALE, REVIEWING) for a in self.artifacts.values()
        )
