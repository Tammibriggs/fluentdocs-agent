"""
Server-Sent Events (SSE) manager for broadcasting progress updates and workspace notifications
In-memory pub/sub system for live progress streaming
"""

import asyncio
from typing import Dict, Set, Callable, Any, Optional
from datetime import datetime, timezone


class SSEManager:
    """Manages SSE connections and broadcasts progress updates"""

    def __init__(self):
        # map workspace_id -> set of async callbacks for workspace notifications
        self._workspace_listeners: Dict[str, Set[Callable[[dict], Any]]] = {}
        # map change_event_id -> set of async callbacks for progress updates
        self._changeevent_listeners: Dict[str, Set[Callable[[dict], Any]]] = {}
        # map change_event_id -> latest snapshot (last state) for late joiners
        self._changeevent_snapshots: Dict[str, dict] = {}
        # map workspace_id -> latest snapshot (last state) for late joiners
        self._workspace_snapshots: Dict[str, dict] = {}

    def register_workspace(self, workspace_id: str, send_cb: Callable[[dict], Any]):
        """Register a new SSE connection for workspace notifications"""
        if workspace_id not in self._workspace_listeners:
            self._workspace_listeners[workspace_id] = set()
        self._workspace_listeners[workspace_id].add(send_cb)

    def unregister_workspace(self, workspace_id: str, send_cb: Callable[[dict], Any]):
        """Unregister a workspace SSE connection"""
        if workspace_id in self._workspace_listeners:
            self._workspace_listeners[workspace_id].discard(send_cb)
            if not self._workspace_listeners[workspace_id]:
                del self._workspace_listeners[workspace_id]

    def register_changeevent(self, change_event_id: str, send_cb: Callable[[dict], Any]):
        """Register a new SSE connection for change event progress"""
        if change_event_id not in self._changeevent_listeners:
            self._changeevent_listeners[change_event_id] = set()
        self._changeevent_listeners[change_event_id].add(send_cb)

    def unregister_changeevent(self, change_event_id: str, send_cb: Callable[[dict], Any]):
        """Unregister a change event SSE connection"""
        if change_event_id in self._changeevent_listeners:
            self._changeevent_listeners[change_event_id].discard(send_cb)
            if not self._changeevent_listeners[change_event_id]:
                del self._changeevent_listeners[change_event_id]

    async def send_workspace_notification(
        self,
        workspace_id: str,
        notification_type: str,
        data: dict
    ):
        """Send workspace notification to all connected clients and update snapshot"""
        payload = {
            "type": notification_type,
            "workspace_id": workspace_id,
            "data": data,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }

        # Update snapshot for late joiners
        self._workspace_snapshots[workspace_id] = payload

        listeners = list(self._workspace_listeners.get(workspace_id, []))
        disconnected = set()

        for send_cb in listeners:
            try:
                await send_cb(payload)
            except Exception as e:
                print(f"Error sending workspace notification: {e}")
                disconnected.add(send_cb)

        # Clean up disconnected clients
        for send_cb in disconnected:
            self.unregister_workspace(workspace_id, send_cb)

    async def send_progress(
        self,
        change_event_id: str,
        step: str,
        status: str,
        message: str,
        details: Optional[dict] = None
    ):
        """Send progress update to all connected clients and update snapshot"""
        payload = {
            "step": step,
            "status": status,
            "message": message,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "details": details or {}
        }

        # Update snapshot for late joiners
        self._changeevent_snapshots[change_event_id] = payload

        listeners = list(self._changeevent_listeners.get(change_event_id, []))
        disconnected = set()

        for send_cb in listeners:
            try:
                await send_cb(payload)
            except Exception as e:
                print(f"Error sending progress update: {e}")
                disconnected.add(send_cb)

        # Clean up disconnected clients
        for send_cb in disconnected:
            self.unregister_changeevent(change_event_id, send_cb)

    def get_changeevent_snapshot(self, change_event_id: str) -> Optional[dict]:
        """Get the latest snapshot for a change event (for new connections)"""
        return self._changeevent_snapshots.get(change_event_id)

    def clear_changeevent_snapshot(self, change_event_id: str):
        """Clear snapshot when a change event is no longer needed"""
        self._changeevent_snapshots.pop(change_event_id, None)

    def get_workspace_snapshot(self, workspace_id: str) -> Optional[dict]:
        """Get the latest snapshot for a workspace (for new connections)"""
        return self._workspace_snapshots.get(workspace_id)

    def clear_workspace_snapshot(self, workspace_id: str):
        """Clear snapshot when a workspace is no longer needed"""
        self._workspace_snapshots.pop(workspace_id, None)


# Global SSE manager instance
sse_manager = SSEManager()
