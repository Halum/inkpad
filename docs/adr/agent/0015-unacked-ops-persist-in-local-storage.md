# Unacked ops persist in localStorage, one key per op

Status: agent decision, awaiting review. Refines 0009 (the offline part).

A device keeps every op the server has not acked in memory and in localStorage, one key per op: `inkpad:op:<sheetId>:<opId>` holding `{ seq, msg, v1? }`. One key per op means two tabs never overwrite each other's queue; `seq` (microseconds, always rising) restores send order. An ack, or a refusal without `retry`, removes the key. A resent op id is harmless on the server, so two tabs sending the same op is fine. If localStorage throws, the op stays in memory only and the pill says "Not saved on this device" until it is acked.

Any app load flushes: for every sheet with queued ops other than the one being opened, a bare socket sends the ops once the first message arrives and closes when they are settled (retry with the usual backoff). A deleted sheet (`gone`) stops its flush and leaves the ops stored. On pagehide the open sheet resends its queue if the socket is open.

v1 kept a page's unsaved ink as an array under `inkpad:<sheetId>:<pageId>`. On every load such arrays become add ops with the server's deterministic stroke ids (sha256 written in the page app, because crypto.subtle needs https), so strokes the server already has are ignored. The old key is deleted when the last op converted from it is settled; ops carry the key in their stored record, so a reload in between does not convert twice.

The pill: "Saved" (nothing waiting), "N waiting" (live, ops unacked), "Offline (N waiting)" (socket down, ops unacked), "Not saved on this device" (storage failed), and the existing "Not saved: <reason>" for a refusal. With the socket down and nothing waiting the pill says "Offline", so "Saved" only ever means live with nothing waiting (review round 1: Sajjad wants to see the connection state).
