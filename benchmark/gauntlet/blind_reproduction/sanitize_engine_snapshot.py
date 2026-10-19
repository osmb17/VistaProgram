"""Copy an engine tree, removing human-readable answer carriers without touching logic:
   - every docstring (module/class/function)          -> removed
   - every comment                                     -> removed (ast.unparse)
   - InputField(..., hint="...") keyword               -> hint=""
   - template `description` string assignments         -> ""
   - log.<level>(..., detail="...") explanation text    -> "" (the main log line is kept)
Executable logic, numbers, log/notes strings emitted at run time are left as-is."""
import ast, sys, pathlib

class S(ast.NodeTransformer):
    def _strip_doc(self, node):
        b = node.body
        if b and isinstance(b[0], ast.Expr) and isinstance(getattr(b[0], 'value', None), ast.Constant) and isinstance(b[0].value.value, str):
            node.body = b[1:] or [ast.Pass()]
        return node
    def visit_Module(self, n): self.generic_visit(n); return self._strip_doc(n)
    def visit_ClassDef(self, n): self.generic_visit(n); return self._strip_doc(n)
    def visit_FunctionDef(self, n): self.generic_visit(n); return self._strip_doc(n)
    def visit_AsyncFunctionDef(self, n): self.generic_visit(n); return self._strip_doc(n)
    def visit_Call(self, n):
        self.generic_visit(n)
        f = n.func
        name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")
        if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "log":
            for kw in n.keywords:
                if kw.arg == "detail":
                    kw.value = ast.Constant("")
        if name == "InputField":
            for kw in n.keywords:
                if kw.arg == "hint":
                    kw.value = ast.Constant("")
        return n
    def visit_Assign(self, n):
        self.generic_visit(n)
        for t in n.targets:
            tn = t.attr if isinstance(t, ast.Attribute) else (t.id if isinstance(t, ast.Name) else None)
            if tn == "description" and isinstance(n.value, (ast.Constant, ast.JoinedStr, ast.BinOp)):
                n.value = ast.Constant("")
        return n
    def visit_AnnAssign(self, n):
        self.generic_visit(n)
        t = n.target
        tn = t.id if isinstance(t, ast.Name) else None
        if tn == "description" and n.value is not None:
            n.value = ast.Constant("")
        return n

src, dst = map(pathlib.Path, sys.argv[1:3])
for p in sorted(src.rglob("*.py")):
    tree = S().visit(ast.parse(p.read_text()))
    ast.fix_missing_locations(tree)
    out = dst / p.relative_to(src)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("# sanitized copy: docstrings, comments, input hints and template descriptions removed; logic unchanged\n" + ast.unparse(tree) + "\n")
print("ok")
