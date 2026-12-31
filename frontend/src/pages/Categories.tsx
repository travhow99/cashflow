import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Category } from "../api";

export default function Categories() {
  const qc = useQueryClient();
  const { data: cats = [] } = useQuery({ queryKey: ["categories"], queryFn: () => api.get<Category[]>("/api/categories") });
  const [f, setF] = useState({ name: "", group: "", kind: "expense", is_discretionary: false });
  const [err, setErr] = useState("");
  const add = useMutation({
    mutationFn: () => api.post("/api/categories", { ...f, group: f.group || null }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["categories"] }); setF({ ...f, name: "" }); setErr(""); },
    onError: (e: Error) => setErr(e.message),
  });
  const toggle = useMutation({
    mutationFn: (c: Category) => api.put(`/api/categories/${c.id}`, { ...c, is_discretionary: !c.is_discretionary }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["categories"] }),
  });
  const del = useMutation({
    mutationFn: (c: Category) => api.del(`/api/categories/${c.id}`),
    onSuccess: () => qc.invalidateQueries(),
  });
  return (
    <>
      <h1>Categories</h1>
      <p className="muted">Discretionary categories (groceries, gas, dining…) set the daily spending allowance in Safe-to-spend.</p>
      <form className="row" onSubmit={(e) => { e.preventDefault(); add.mutate(); }}>
        <label>Name<input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} required /></label>
        <label>Group<input value={f.group} onChange={(e) => setF({ ...f, group: e.target.value })} /></label>
        <label>Kind<select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option>expense</option><option>income</option></select></label>
        <label className="check"><input type="checkbox" checked={f.is_discretionary} onChange={(e) => setF({ ...f, is_discretionary: e.target.checked })} />Discretionary</label>
        <button type="submit">Add</button>
      </form>
      {err && <p className="error">{err}</p>}
      <table>
        <thead><tr><th>Group</th><th>Name</th><th>Kind</th><th>Discretionary</th><th /></tr></thead>
        <tbody>{cats.map((c) => (
          <tr key={c.id}><td className="muted">{c.group}</td><td>{c.name}</td><td>{c.kind}</td>
            <td><input type="checkbox" checked={c.is_discretionary} onChange={() => toggle.mutate(c)} /></td>
            <td className="actions"><button className="ghost" onClick={() => confirm(`Delete "${c.name}"? Its transactions become uncategorized.`) && del.mutate(c)}>Delete</button></td>
          </tr>))}</tbody>
      </table>
    </>
  );
}
