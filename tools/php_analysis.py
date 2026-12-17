"""Bounded static PHP analysis. Unknown calls are data, never executed."""
from copy import deepcopy
import re

from tree_sitter import Language, Parser
import tree_sitter_php

# Any of these means a PHP source can declare state sensors. The compiler and the
# input inventory share it, so a source cannot be skipped without being reported.
STATE_MARKER = re.compile(r"create_state_index\s*\(|discover_state\s*\(|SensorType::State|SensorState::|StateTranslation::"
                          r"|withStateTranslations|withStates\s*\(|['\"]sensor_class['\"]\s*=>\s*['\"]state['\"]")
# Calls that cannot change a variable passed to them. Any other may take it by reference.
PURE_FUNCTIONS = frozenset("""
    create_state_index discover_sensor discover_sensors isset empty is_numeric is_array is_null is_string count in_array
    base_path strtolower strtoupper ucfirst ucwords trim rtrim ltrim intval floatval strval round floor ceil abs min max
    hexdec dechex explode implode sprintf substr strlen strpos strrpos strstr str_contains str_starts_with str_ends_with
    str_pad strrev strtr stripos substr_count nl2br number_format array_keys array_values array_merge array_key_exists array_map array_filter array_search array_slice
    array_combine array_flip array_unique array_column collect app print_r var_export json_encode d_echo
""".split())
PURE_METHODS = frozenset(("withStates", "withStateTranslations", "discover", "push", "put", "get", "walk", "has", "contains", "pluck", "getAttribute"))
NUMERIC = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def numeric_string(value):
    return isinstance(value, str) and bool(NUMERIC.fullmatch(value.strip(" \t\r\n\v\f")))


CALLS = ("function_call_expression", "member_call_expression", "nullsafe_member_call_expression", "scoped_call_expression")


class Unknown:
    def __init__(self, expression, origin=None):
        self.expression = expression
        self.origin = origin

    def __repr__(self):
        return "Unknown(" + repr(self.expression) + ", " + repr(self.origin) + ")"


class Closure(Unknown):
    """An arrow function held in a variable, with the values it captured."""
    def __init__(self, node, env):
        super().__init__(node.text.decode("utf-8"))
        self.node = node
        self.env = env

    def __deepcopy__(self, memo):
        return self

    def __repr__(self):
        return "Closure(" + str(id(self)) + ")"


class DeviceValues(dict):
    def get(self, key, default=None):
        return super().get(key) if key in self else Unknown("Unmodelled device field", "device:unsupported")


def device_dependent(value):
    if isinstance(value, Unknown):
        return bool(value.origin and value.origin.startswith("device:"))
    if isinstance(value, dict):
        return any(device_dependent(item) for item in value.values())
    if isinstance(value, Template):
        return any(device_dependent(item) for item in value.parts)
    return False


class Template:
    def __init__(self, parts):
        self.parts = []
        for part in parts:
            self.parts.extend(part.parts if isinstance(part, Template) else [part])

    def __repr__(self):
        return "Template(" + repr(self.parts) + ")"


class OidChoices:
    """Only numeric OID alternatives; never used to combine labels or severity."""
    def __init__(self, values):
        self.values = sorted(set(value for value in values if value is not None))
        if not self.values or len(self.values) > 64:
            raise LimitExceeded("Numeric OID alternative limit")

    def __repr__(self):
        return "OidChoices(" + repr(self.values) + ")"


class LimitExceeded(ValueError):
    pass


def source_structure(source):
    """Resolve an OS class's parents, traits, methods and includes using namespace/import syntax."""
    if len(source) > 2 * 1024 * 1024:
        raise LimitExceeded("PHP source size limit")
    tree = Parser(Language(tree_sitter_php.language_php())).parse(source)
    if tree.root_node.has_error or tree.root_node.descendant_count > 200000:
        raise ValueError("Unsupported PHP class routing syntax")
    namespace, aliases, parents, traits, methods, namespaces = "", {}, [], [], {}, 0
    pending = list(tree.root_node.named_children)
    for node in pending:
        if node.type == "namespace_definition":
            namespaces += 1
            if namespaces > 1:
                raise ValueError("Multiple PHP namespaces require routing analysis")
            name = next((child for child in node.named_children if child.type == "namespace_name"), None)
            if name:
                namespace = name.text.decode()
            body = node.child_by_field_name("body")
            if body:
                pending.extend(body.named_children)
        elif node.type == "namespace_use_declaration":
            for clause in node.named_children:
                if clause.type == "namespace_use_clause":
                    match = re.fullmatch(r"([A-Za-z_\\][A-Za-z0-9_\\]*)(?:\s+as\s+([A-Za-z_][A-Za-z0-9_]*))?", clause.text.decode())
                    if match:
                        aliases[match[2] or match[1].split("\\")[-1]] = match[1].lstrip("\\")
        elif node.type in ("class_declaration", "trait_declaration"):
            def qualified(name):
                parts = name.lstrip("\\").split("\\")
                if name.startswith("\\"):
                    return name[1:]
                if parts[0] in aliases:
                    return "\\".join([aliases[parts[0]], *parts[1:]])
                return "\\".join([namespace, name]).lstrip("\\")
            base = next((child for child in node.named_children if child.type == "base_clause"), None)
            if base and base.named_children:
                parents.append(qualified(base.named_children[0].text.decode()))
            for member in node.child_by_field_name("body").named_children:
                if member.type == "use_declaration":
                    adapted = any(child.type == "use_list" and child.named_children for child in member.named_children)
                    traits.extend((qualified(child.text.decode()), adapted) for child in member.named_children if child.type in ("name", "qualified_name"))
                elif member.type == "method_declaration":
                    methods[member.child_by_field_name("name").text.decode().lower()] = member.text.decode("utf-8", "replace")
    pending = [tree.root_node]
    while pending:
        node = pending.pop()
        if node.type in ("include_expression", "require_expression", "include_once_expression", "require_once_expression"):
            return parents, traits, methods, True
        pending.extend(node.named_children)
    return parents, traits, methods, False


def parent_class(source):
    return source_structure(source)[0]


def known(value):
    if isinstance(value, (Unknown, Template, OidChoices)):
        return False
    if isinstance(value, dict):
        return all(known(item) for item in value.values())
    return True


def php_truth(value):
    return value not in ("", "0") if isinstance(value, str) else bool(value)


def php_string(value):
    if value is None or value is False:
        return ""
    if value is True:
        return "1"
    return str(value) if isinstance(value, (str, int)) else Unknown("Unsupported PHP string conversion")


def identity(value):
    if isinstance(value, Unknown):
        return ("runtime", value.expression, value.origin)
    if isinstance(value, Template):
        return tuple(identity(part) for part in value.parts)
    if isinstance(value, OidChoices):
        return ("oid-alternatives", tuple(value.values))
    if isinstance(value, dict):
        return ("unsupported", repr(value))
    return value


def describe(value):
    if isinstance(value, Unknown):
        return {"runtime": value.expression, **({"origin": value.origin} if value.origin else {})}
    if isinstance(value, Template):
        return {"parts": [describe(part) for part in value.parts]}
    if isinstance(value, OidChoices):
        return {"oidAlternatives": value.values}
    return value


def bounded(value, depth=0):
    if depth > 64:
        raise LimitExceeded("PHP value nesting limit")
    if isinstance(value, str) and len(value) > 65536:
        raise LimitExceeded("PHP string size limit")
    if type(value) is int and not -(2 ** 63) <= value < 2 ** 63:
        raise LimitExceeded("PHP integer size limit")
    if isinstance(value, Template):
        if len(value.parts) > 256:
            raise LimitExceeded("PHP template size limit")
        for part in value.parts:
            bounded(part, depth + 1)
    if isinstance(value, dict):
        if len(value) > 4096:
            raise LimitExceeded("PHP array size limit")
        for key, item in value.items():
            bounded(key, depth + 1)
            bounded(item, depth + 1)
    return value


class Analyser:
    def __init__(self, path="fixture.php", context=None, routing=False, overridden=(), settings=None):
        self.path = path
        self.context = context or {}
        self.facts = []
        self.problems = []
        self.steps = 0
        self.routing = routing
        self.includes = []
        self.methods = {}
        self.constants = {}
        self.calls = []
        self.returns = []
        self.sensors = {}
        self.translated = set()
        self.unfinished = set()
        self.overridden = frozenset(overridden)
        self.settings = settings
        self.depth = 0
        self.allocations = 0

    def problem(self, node, reason):
        self.problems.append({"path": self.path, "line": node.start_point.row + 1, "reason": reason})

    def members(self, root):
        """Index the methods and constants that self:: can only mean in this file."""
        pending, classes = [root], []
        while pending:
            node = pending.pop()
            if node.type in ("class_declaration", "trait_declaration"):
                classes.append(node)
            elif node.type in ("program", "namespace_definition", "compound_statement"):
                pending.extend(node.named_children)
        if len(classes) != 1:
            return
        for member in classes[0].child_by_field_name("body").named_children:
            if member.type == "method_declaration":
                # In a trait, self:: is the class using it, whose own methods win.
                if self.text(member.child_by_field_name("name")).lower() not in self.overridden:
                    self.methods[self.text(member.child_by_field_name("name")).lower()] = member
            elif member.type == "const_declaration":
                for element in member.named_children:
                    if element.type == "const_element":
                        self.constants[self.text(element.named_children[0])] = element.named_children[-1]

    def resolve(self, key, evaluate):
        """Evaluate a same-class member, keeping nothing unless it is free of effects and problems."""
        if key in self.calls or len(self.calls) >= 8:
            return None
        before = len(self.facts), len(self.problems), len(self.includes)
        sensors, translated = dict(self.sensors), set(self.translated)
        self.calls.append(key)
        try:
            value = evaluate()
        finally:
            self.calls.pop()
        if before == (len(self.facts), len(self.problems), len(self.includes)) and sensors == self.sensors:
            return value
        del self.facts[before[0]:], self.problems[before[1]:], self.includes[before[2]:]
        self.sensors, self.translated = sensors, translated
        return None

    def bind(self, function, node, args):
        """Match plain positional arguments to parameters, or None if that needs more of PHP's rules."""
        supplied = [item for item in node.child_by_field_name("arguments").named_children if item.type != "comment"]
        if any(item.type != "argument" or item.child_by_field_name("name") or item.named_children[-1].type == "variadic_unpacking" for item in supplied):
            return None
        local = {}
        for index, parameter in enumerate(item for item in function.child_by_field_name("parameters").named_children if item.type != "comment"):
            default = parameter.child_by_field_name("default_value")
            if parameter.type != "simple_parameter" or parameter.child_by_field_name("reference_modifier") or index >= len(args) and default is None:
                return None
            local[self.text(parameter.child_by_field_name("name"))] = deepcopy(args[index]) if index < len(args) else self.expr(default, {})
        return local

    def invoke(self, closure, node, args, env):
        """Evaluate an arrow function where it is called. Its sensors belong to that call."""
        bound = self.bind(closure.node, node, args) if self.depth < 8 else None
        if bound is None:
            return Unknown(self.text(node))
        self.depth += 1
        try:
            return self.expr(closure.node.child_by_field_name("body"), {**deepcopy(closure.env), **bound, "@conditions": deepcopy(env.get("@conditions", []))})
        finally:
            self.depth -= 1

    def setting(self, args):
        """An OS setting, from the definition that selected this source."""
        if self.settings is None or len(args) < 2 or args[0] != self.context.get("os") or not isinstance(args[1], str):
            return None
        own, defined = self.settings
        if args[1] in own:
            # A list or map is set, so the default doesn't apply either.
            return own[args[1]] if isinstance(own[args[1]], (str, bool, int)) else None
        # Absence only means the default for something OS definitions do set.
        # Anything else is configured elsewhere and stays unknown.
        return (args[2] if len(args) > 2 else False) if args[1] in defined else None

    def call(self, node, args, env):
        """Inline a same-class static method when every reachable return gives one value."""
        text = self.text(node)
        method = self.methods.get(self.text(node.child_by_field_name("name")).lower())
        modifiers = {child.type: self.text(child).lower() for child in method.named_children} if method else {}
        scope = self.text(node.child_by_field_name("scope")).lower()
        # A subclass can replace what static:: means, unless the method is private.
        if "static_modifier" not in modifiers or scope != "self" and modifiers.get("visibility_modifier") != "private":
            return Unknown(text)
        bound = self.bind(method, node, args)
        if bound is None:
            return Unknown(text)
        local = {"$device": env.get("$device"), "@states": {}, "@conditions": [], **bound}

        def evaluate():
            self.returns.append([])
            try:
                remaining = self.block(method.child_by_field_name("body"), [local])
            finally:
                results = self.returns.pop()
            if remaining or not results or any(repr(value) != repr(results[0]) for value in results):
                return None
            return results[0]
        value = self.resolve(("method", self.text(method.child_by_field_name("name")).lower()), evaluate)
        return value if value is not None else Unknown(text)

    def constant(self, name, text):
        element = self.constants.get(name)
        value = self.resolve(("constant", name), lambda: self.expr(element, {})) if element else None
        return deepcopy(value) if value is not None else Unknown(text)

    def has_translations(self, node):
        pending = [node]
        while pending:
            child = pending.pop()
            self.step()
            if child.type in ("member_call_expression", "nullsafe_member_call_expression") and self.text(child.child_by_field_name("name")) in ("withStates", "withStateTranslations"):
                return True
            pending.extend(child.named_children)
        return False

    def by_reference(self, node, env):
        """Arguments that a call outside PURE_FUNCTIONS could change."""
        name = self.text(node.child_by_field_name("function")).lstrip("\\").lower()
        if node.type == "function_call_expression" and (name in PURE_FUNCTIONS or name.startswith("snmp")):
            return []
        if isinstance(env.get(self.text(node.child_by_field_name("function"))), Closure):
            parameters = env[self.text(node.child_by_field_name("function"))].node.child_by_field_name("parameters").named_children
            if not any(child.type == "reference_modifier" for parameter in parameters for child in parameter.children):
                return []
        if node.type == "scoped_call_expression" and self.text(node.child_by_field_name("scope")).split("\\")[-1] in ("StateTranslation", "SnmpQuery", "LibrenmsConfig"):
            return []
        if node.type.endswith("member_call_expression") and self.text(node.child_by_field_name("name")) in PURE_METHODS:
            return []
        arguments = node.child_by_field_name("arguments")
        supplied = [item.named_children[-1] for item in arguments.named_children if item.type == "argument"] if arguments else []
        target = node.child_by_field_name("scope") or node.child_by_field_name("object")
        method = self.methods.get(self.text(node.child_by_field_name("name")).lower()) if target and self.text(target).lower() in ("self", "static", "$this") else None
        if method and not any(child.type == "reference_modifier" for parameter in method.child_by_field_name("parameters").named_children for child in parameter.children):
            return []
        return supplied

    def invalidate(self, names, env):
        for name in names:
            value = env.get(name)
            # Objects are handles, and the device is modelled separately.
            if name in env and name != "$device" and (isinstance(value, Closure) or not isinstance(value, Unknown)) and not (isinstance(value, dict) and "@sensor" in value):
                env[name] = Unknown("Possibly changed value " + name)

    @staticmethod
    def untranslated(value):
        return isinstance(value, dict) and "@sensor" in value and value["@sensor"].get("sensor_class") == "state" and not value.get("@translated")

    def translate(self, target):
        target["@translated"] = True
        self.translated.update([target["@id"]])

    def reassigned(self, node, env):
        """Variables this code can change, whose earlier value is stale once it has run."""
        names, pending = set(), [node]
        while pending:
            child = pending.pop()
            self.step()
            pending.extend(child.named_children)
            if child.type in ("assignment_expression", "augmented_assignment_expression", "reference_assignment_expression"):
                targets = [child.child_by_field_name("left")]
            elif child.type in ("update_expression", "unset_statement", "by_ref"):
                targets = child.named_children
            elif child.type == "foreach_statement":
                targets = child.named_children[1:2]
            elif child.type in CALLS:
                targets = self.by_reference(child, env)
            else:
                continue
            while targets:
                target = targets.pop()
                if target.type == "variable_name":
                    names.add(self.text(target))
                elif target.type in ("subscript_expression", "member_access_expression"):
                    targets.extend(target.named_children[:1])
                elif target.type in ("list_literal", "pair", "by_ref"):
                    targets.extend(target.named_children)
        if any(isinstance(env.get(name), Closure) for name in names):
            # What a replaced arrow function does with its arguments is unknown.
            return self.reassigned(node, {name: value for name, value in env.items() if name not in names})
        return names

    def guarded(self, node, condition, env, negate=False):
        """Copy an environment for one branch, recording a guard that depends on the device."""
        branch = deepcopy(env)
        if not known(condition) and (self.routing or device_dependent(condition) or "$this" in self.text(node) or "$device" in self.text(node)):
            guard = self.condition(node, env)
            branch.setdefault("@conditions", []).append({"not": guard} if negate else guard)
        return branch

    def condition(self, node, env):
        if node.type == "parenthesized_expression":
            return self.condition(node.named_children[0], env)
        if node.type == "binary_expression":
            left, right = node.child_by_field_name("left"), node.child_by_field_name("right")
            operator = node.text[left.end_byte - node.start_byte:right.start_byte - node.start_byte].decode().strip()
            if operator in ("&&", "||"):
                return {"all" if operator == "&&" else "any": [self.condition(left, env), self.condition(right, env)]}
            if operator in ("==", "===", "!=", "!==") and left.type == "subscript_expression":
                children = left.named_children
                if self.text(children[0]) == "$device" and len(children) == 2:
                    field, expected = self.expr(children[1], env), self.expr(right, env)
                    if field in ("os", "os_group", "hardware", "version", "sysObjectID") and isinstance(expected, str):
                        return {"field": field, "op": "equals" if operator in ("==", "===") else "notEquals", "value": expected}
            if operator in ("==", "===", "!=", "!=="):
                field_value, expected = self.expr(left, env), self.expr(right, env)
                if isinstance(field_value, Unknown) and field_value.origin and field_value.origin.startswith("device:"):
                    field = field_value.origin.split(":", 1)[1]
                    if field in ("os", "hardware", "version", "sysObjectID") and isinstance(expected, str):
                        return {"field": field, "op": "equals" if operator in ("==", "===") else "notEquals", "value": expected}
        if node.type == "function_call_expression":
            name = self.text(node.child_by_field_name("function"))
            arguments = node.child_by_field_name("arguments").named_children
            if arguments:
                value_node = arguments[0].named_children[0]
                symbolic = self.expr(value_node, env)
                if isinstance(symbolic, Unknown) and symbolic.origin and symbolic.origin.startswith("device:"):
                    field = symbolic.origin.split(":", 1)[1]
                    if name == "isset" and field in ("os", "hardware", "version", "sysObjectID"):
                        return {"field": field, "op": "present"}
                    if name in ("strstr", "str_contains") and len(arguments) == 2 and field in ("hardware", "version", "sysObjectID"):
                        expected = self.expr(arguments[1].named_children[0], env)
                        if isinstance(expected, str):
                            return {"field": field, "op": "contains", "value": expected}
                if value_node.type == "subscript_expression" and self.text(value_node.named_children[0]) == "$device":
                    field = self.expr(value_node.named_children[1], env)
                    if name == "isset" and field in ("os", "hardware", "version", "sysObjectID", "os_group"):
                        return {"field": field, "op": "present"}
                    if name in ("strstr", "str_contains") and len(arguments) == 2:
                        expected = self.expr(arguments[1].named_children[0], env)
                        if isinstance(expected, str) and field in ("hardware", "version", "sysObjectID"):
                            return {"field": field, "op": "contains", "value": expected}
        value = self.expr(node, env)
        return php_truth(value) if known(value) else {"unsupported": self.text(node)}

    def step(self):
        self.steps += 1
        if self.steps > 200000 or len(self.facts) > 4096:
            raise LimitExceeded("PHP analysis resource limit")

    @staticmethod
    def text(node):
        return node.text.decode("utf-8") if node else ""

    def args(self, node, env):
        arguments = node.child_by_field_name("arguments") or next((child for child in node.named_children if child.type == "arguments"), None)
        return [bounded(self.expr(item.named_children[-1], env)) for item in arguments.named_children if item.type == "argument"] if arguments else []

    def expr(self, node, env):
        value = self.evaluate(node, env)
        if node is not None:
            if node.type in CALLS and self.by_reference(node, env):
                self.invalidate(set().union(*(self.reference_names(item) for item in self.by_reference(node, env))), env)
            elif node.type in ("augmented_assignment_expression", "reference_assignment_expression"):
                self.invalidate(self.reassigned(node, env) | self.reference_names(node.child_by_field_name("right")), env)
            elif node.type == "anonymous_function":
                for clause in node.named_children:
                    if clause.type == "anonymous_function_use_clause":
                        self.invalidate(self.reassigned(clause, env), env)
        return value

    def reference_names(self, node):
        """The variable a reference to this expression would expose."""
        while node.type in ("subscript_expression", "member_access_expression"):
            node = node.named_children[0]
        return {self.text(node)} if node.type == "variable_name" else set()

    def evaluate(self, node, env):
        self.step()
        if node is None:
            return None
        kind, text = node.type, self.text(node)
        children = node.named_children
        if kind in ("parenthesized_expression", "argument"):
            return self.expr(children[0], env)
        if kind == "integer":
            literal = text.replace("_", "")
            if literal.startswith(("0x", "0X", "0b", "0B", "0o", "0O")):
                return bounded(int(literal, 0))
            return bounded(int(literal, 8 if len(literal) > 1 and literal.startswith("0") else 10))
        if kind == "boolean":
            return text.lower() == "true"
        if kind == "null":
            return None
        if kind == "string":
            return text[1:-1].replace("\\'", "'").replace("\\\\", "\\")
        if kind == "encapsed_string":
            parts = [self.text(item) if item.type == "string_content" else self.expr(item, env) for item in children]
            parts = [php_string(part) if known(part) else part for part in parts]
            return bounded("".join(parts)) if all(isinstance(part, str) for part in parts) else Template(parts)
        if kind == "variable_name":
            return env.get(text, Unknown(text))
        if kind == "array_creation_expression":
            result, position = {}, 0
            for item in children:
                if item.type != "array_element_initializer":
                    continue
                values = item.named_children
                if values and values[0].type == "variadic_unpacking":
                    # Unpacking can replace any earlier key, including an identity.
                    spread = self.expr(values[0].named_children[0], env)
                    if not isinstance(spread, dict):
                        return Unknown(text)
                    for key, value in spread.items():
                        if type(key) is int:
                            # PHP renumbers these after the highest key so far.
                            result[position] = value
                            position += 1
                        else:
                            result[key] = value
                elif len(values) == 1:
                    result[position] = self.expr(values[0], env)
                    position += 1
                elif len(values) == 2:
                    key = self.expr(values[0], env)
                    if isinstance(key, str) and re.fullmatch(r"-?(?:0|[1-9][0-9]*)", key) and str(int(key)) == key and -(2 ** 63) <= int(key) < 2 ** 63:
                        key = int(key)
                    if not isinstance(key, (str, int)):
                        return Unknown(text)
                    if key in result:
                        return Unknown("Duplicate array key")
                    result[key] = self.expr(values[1], env)
                    if type(key) is int:
                        position = max(position, key + 1)
            return result
        if kind == "subscript_expression":
            source, key = self.expr(children[0], env), self.expr(children[1], env) if len(children) > 1 else None
            if isinstance(source, Unknown) and source.origin == "snmp-row" and isinstance(key, str):
                return Unknown(text, "snmp-field")
            return source.get(key, None) if isinstance(source, dict) and isinstance(key, (str, int)) else Unknown(text)
        if kind == "class_constant_access_expression":
            enum, member = self.text(children[0]).split("\\")[-1], self.text(children[-1])
            if enum.lower() == "self":
                return self.constant(member, text)
            if enum == "SensorType" and member == "State":
                return "state"
            if enum in ("Severity", "SensorState"):
                return {"Ok": 0, "Warning": 1, "Error": 2, "Critical": 2, "Unknown": 3}.get(member, Unknown(text))
            return Unknown(text)
        if kind == "assignment_expression":
            value = bounded(self.expr(node.child_by_field_name("right"), env))
            self.assign(node.child_by_field_name("left"), value, env)
            return value
        if kind == "update_expression":
            argument = node.child_by_field_name("argument")
            value = self.expr(argument, env)
            if type(value) is not int:
                return Unknown(text)
            updated = value + (1 if "++" in text else -1)
            self.assign(argument, updated, env)
            return updated if text.startswith(("++", "--")) else value
        if kind == "binary_expression":
            left_node, right_node = node.child_by_field_name("left"), node.child_by_field_name("right")
            operator = node.text[left_node.end_byte - node.start_byte:right_node.start_byte - node.start_byte].decode().strip()
            left = self.expr(left_node, env)
            if operator == "??" and known(left) and left is not None:
                return left
            if operator in ("&&", "and") and known(left) and not php_truth(left):
                return False
            if operator in ("||", "or") and known(left) and php_truth(left):
                return True
            if not known(left) and operator in ("&&", "and", "||", "or", "??"):
                pending = [right_node]
                while pending:
                    child = pending.pop()
                    self.step()
                    if child.type in ("assignment_expression", "augmented_assignment_expression", "update_expression", "include_expression", "require_expression"):
                        raise ValueError("Conditional expression side effects require scope analysis")
                    pending.extend(child.named_children)
            right = self.expr(right_node, env)
            if operator == ".":
                parts = [php_string(part) if known(part) else part for part in (left, right)]
                return bounded("".join(parts)) if all(isinstance(part, str) for part in parts) else Template(parts)
            if operator == "??":
                return right if left is None else left
            if known(left) and known(right):
                if operator in ("===", "!==", "==", "!=") and isinstance(left, dict):
                    return Unknown("PHP array comparison requires scope analysis")
                if operator in ("==", "!=") and (type(left) is not type(right)
                        or isinstance(left, str) and left != right and numeric_string(left) and numeric_string(right)):
                    return Unknown("PHP loose comparison requires coercion")
                if operator in ("===", "=="):
                    return type(left) is type(right) and left == right
                if operator in ("!==", "!="):
                    return type(left) is not type(right) or left != right
                if operator in ("&&", "and"):
                    return php_truth(left) and php_truth(right)
                if operator in ("||", "or"):
                    return php_truth(left) or php_truth(right)
                if operator in ("+", "-", "*", "/", "<", ">", "<=", ">=") and type(left) in (int, float) and type(right) in (int, float):
                    if operator == "+": return left + right
                    if operator == "-": return left - right
                    if operator == "*": return left * right
                    if operator == "/": return left / right if right else Unknown(text)
                    if operator == "<": return left < right
                    if operator == ">": return left > right
                    if operator == "<=": return left <= right
                    if operator == ">=": return left >= right
            return Unknown(text, "device:condition" if device_dependent(left) or device_dependent(right) else None)
        if kind == "unary_op_expression":
            value = self.expr(children[-1], env)
            if known(value):
                if text.startswith("!"): return not php_truth(value)
                if text.startswith("-") and type(value) is int: return -value
            return Unknown(text, "device:condition" if device_dependent(value) else None)
        if kind == "match_expression":
            value = self.expr(node.child_by_field_name("condition"), env)
            default = None
            alternatives = []
            for arm in node.child_by_field_name("body").named_children:
                if arm.type == "comment":
                    continue
                if not known(value):
                    expression = arm.child_by_field_name("return_expression")
                    if self.has_translations(expression):
                        self.problem(node, "Runtime match selects state translations")
                    alternatives.append(self.expr(expression, env) if expression.type in ("string", "null", "variable_name") else Unknown("Non-literal OID alternative"))
                if arm.type == "match_default_expression":
                    default = arm.child_by_field_name("return_expression")
                elif arm.type == "match_conditional_expression":
                    nodes = arm.child_by_field_name("conditional_expressions").named_children
                    if known(value) and any(item.type not in ("string", "integer", "boolean", "null", "variable_name", "class_constant_access_expression") for item in nodes):
                        return Unknown("Unsupported match case expression")
                    tests = [self.expr(item, env) for item in nodes] if known(value) else []
                    if known(value) and any(not known(test) for test in tests):
                        return Unknown("Runtime match case")
                    if known(value) and any(type(value) is type(test) and value == test for test in tests):
                        return self.expr(arm.child_by_field_name("return_expression"), env)
            if not known(value) and alternatives and all(option is None or isinstance(option, str) and re.fullmatch(r"\.?[0-2](?:\.[0-9]+)+", option) for option in alternatives):
                return OidChoices(alternatives) if any(option is not None for option in alternatives) else None
            return self.expr(default, env) if known(value) and default else Unknown(text)
        if kind == "function_call_expression":
            name, args = self.text(node.child_by_field_name("function")), self.args(node, env)
            if isinstance(env.get(name), Closure):
                return self.invoke(env[name], node, args, env)
            if name == "create_state_index" and len(args) >= 2:
                if node.parent.type != "expression_statement":
                    raise ValueError("State registration in an expression requires scope analysis")
                env.setdefault("@states", {})[identity(args[0])] = deepcopy(args[1])
            elif name == "discover_sensor" and len(args) >= 6 and args[1] == "state":
                if node.parent.type != "expression_statement":
                    raise ValueError("Sensor discovery in an expression requires scope analysis")
                self.emit(args[5], args[3], env.get("@states", {}).get(identity(args[5])), node, env)
            elif name in ("is_numeric", "is_array", "isset", "empty") and args and known(args[0]):
                if name == "is_numeric": return type(args[0]) in (int, float) or numeric_string(args[0])
                if name == "is_array": return isinstance(args[0], dict)
                if name == "isset": return args[0] is not None
                return not php_truth(args[0])
            elif name == "count" and args and isinstance(args[0], dict):
                return len(args[0])
            elif name == "in_array" and len(args) >= 2 and known(args[0]) and isinstance(args[1], dict):
                return args[0] in args[1].values()
            elif name == "base_path" and args and isinstance(args[0], str):
                return args[0]
            elif name in ("strtolower", "trim", "rtrim", "ltrim") and args and isinstance(args[0], str):
                if name == "strtolower": return args[0].lower()
                chars = args[1] if len(args) > 1 and isinstance(args[1], str) else None
                return getattr(args[0], {"trim": "strip", "rtrim": "rstrip", "ltrim": "lstrip"}[name])(chars)
            elif name in ("snmpwalk_cache_oid", "snmpwalk_cache_multi_oid", "snmpwalk_cache_twopart_oid", "snmpwalk_cache_threepart_oid",
                          "snmpwalk_cache_triple_oid", "snmp_get_multi", "snmp_get_multi_oid"):
                return Unknown(text, "snmp-table")
            if name.startswith("snmp_"):
                return Unknown(text, "snmp-scalar")
            return Unknown(text, "device:condition" if any(device_dependent(arg) for arg in args) else None)
        if kind in ("include_expression", "require_expression", "include_once_expression", "require_once_expression"):
            path = self.expr(children[0], env) if children else Unknown(text)
            if isinstance(path, str):
                self.includes.append({"path": path, "conditions": deepcopy(env.get("@conditions", []))})
            else:
                self.problems.append({"path": self.path, "line": node.start_point.row + 1, "reason": "Runtime include path"})
            return Unknown(text)
        if kind == "scoped_call_expression":
            scope, name, args = self.text(node.child_by_field_name("scope")).split("\\")[-1], self.text(node.child_by_field_name("name")), self.args(node, env)
            if scope == "StateTranslation" and name == "define" and len(args) >= 3:
                return {"descr": args[0], "value": args[1], "generic": args[2]}
            if scope.lower() in ("self", "static"):
                return self.call(node, args, env)
            if scope == "LibrenmsConfig" and name == "getOsSetting":
                value = self.setting(args)
                return value if value is not None else Unknown(text)
            if scope == "SnmpQuery":
                return Unknown(text, "snmp-table" if name in ("walk", "multiwalk") else "snmp-query")
            return Unknown(text)
        if kind == "object_creation_expression" and children and self.text(children[0]).split("\\")[-1] == "Sensor":
            args = self.args(node, env)
            if not args or not isinstance(args[0], dict):
                return Unknown(text)
            # One expression can build many sensors, and each needs its own states.
            self.allocations += 1
            if args[0].get("sensor_class") == "state":
                self.sensors[self.allocations] = node
            return {"@sensor": args[0], "@id": self.allocations}
        if kind == "member_call_expression":
            target = self.expr(node.child_by_field_name("object"), env)
            name, args = self.text(node.child_by_field_name("name")), self.args(node, env)
            if self.text(node.child_by_field_name("object")) == "$this" and name in ("getDevice", "getDeviceArray"):
                return env["$device"]
            if self.text(node.child_by_field_name("object")) == "$this" and name == "getName" and self.context.get("os"):
                return self.context["os"]
            if isinstance(target, Unknown) and target.origin in ("snmp-query", "snmp-table"):
                return Unknown(text, "snmp-table" if name in ("walk", "multiwalk", "valuesByIndex", "valuesByIndexNumber") else target.origin)
            if name == "discover" and args and isinstance(args[0], dict):
                sensor = args[0].get("@sensor")
                if isinstance(sensor, dict) and sensor.get("sensor_class") == "state":
                    states = env.get("@states", {}).get(identity(sensor.get("sensor_type")))
                    if states is not None:
                        self.translate(args[0])
                        self.emit(sensor.get("sensor_type"), sensor.get("sensor_oid"), states, node, env)
                return args[0]
            if name == "withStateTranslations" and len(args) >= 2 and isinstance(target, dict) and "@sensor" in target:
                sensor = target["@sensor"]
                if sensor.get("sensor_class") == "state":
                    self.translate(target)
                    self.emit(sensor.get("sensor_type"), sensor.get("sensor_oid"), args[1], node, env)
            if name == "withStates":
                sensor = target.get("@sensor") if isinstance(target, dict) else None
                if not isinstance(sensor, dict):
                    self.problem(node, "State translations on a runtime sensor")
                elif isinstance(sensor.get("sensor_class"), Unknown):
                    self.problem(node, "Runtime sensor class")
                elif sensor.get("sensor_class") == "state":
                    self.translate(target)
                    self.emit(sensor.get("sensor_type"), sensor.get("sensor_oid"), args[0] if len(args) == 1 else None, node, env)
                # Eloquent's fluent setter returns the sensor itself.
                return target
            return Unknown(text)
        if kind == "member_access_expression":
            target = self.expr(node.child_by_field_name("object"), env)
            if target == "state" and self.text(node.child_by_field_name("name")) == "value":
                return target  # SensorType::State->value, also through a variable
            return target.get(self.text(node.child_by_field_name("name"))) if isinstance(target, DeviceValues) else Unknown(text)
        if kind == "conditional_expression":
            condition = self.expr(node.child_by_field_name("condition"), env)
            if known(condition):
                selected = node.child_by_field_name("body" if php_truth(condition) else "alternative")
                return self.expr(selected, env) if selected else condition
            branches = [(field, node.child_by_field_name(field)) for field in ("body", "alternative")]
            if any(branch and self.has_translations(branch) for _, branch in branches):
                for field, branch in branches:
                    # The value is unknown either way, but a sensor built here is not.
                    if branch:
                        value = self.expr(branch, self.guarded(node.child_by_field_name("condition"), condition, env, field == "alternative"))
                        if self.untranslated(value):
                            self.unfinished.add(value["@id"])
            for _, branch in branches:
                if branch:
                    self.invalidate(self.reassigned(branch, env), env)
        if kind in ("anonymous_function", "arrow_function") and self.has_translations(node):
            self.problem(node, "State translations inside a closure")
        elif kind == "arrow_function" and not any(child.type == "reference_modifier" for child in node.children):
            return Closure(node, deepcopy({name: value for name, value in env.items() if name != "@states"}))
        return Unknown(text)

    def assign(self, node, value, env):
        if node.type == "variable_name":
            # PHP arrays have value semantics (copy on write), unlike Python dicts.
            env[self.text(node)] = deepcopy(value)
        elif node.type == "list_literal":
            # Slots can be skipped ([, $b]) or keyed (['name' => $b]).
            slots = [[]]
            for child in node.children:
                if child.type == ",":
                    slots.append([])
                elif child.is_named:
                    slots[-1].append(child)
            for index, slot in enumerate(slots):
                if slot:
                    key, child = self.expr(slot[0], env) if len(slot) == 2 else index, slot[-1]
                    self.assign(child, value.get(key, Unknown(self.text(child))) if isinstance(value, dict) and isinstance(key, (str, int)) else Unknown(self.text(child)), env)
        elif node.type == "subscript_expression":
            children = node.named_children
            target = self.expr(children[0], env)
            if isinstance(target, dict):
                key = self.expr(children[1], env) if len(children) > 1 else max((key for key in target if type(key) is int), default=-1) + 1
                if isinstance(key, (str, int)):
                    target[key] = value

    def emit(self, sensor_type, oid, states, node, env):
        if not isinstance(states, dict) or not states or not known(states):
            self.problems.append({"path": self.path, "line": node.start_point.row + 1, "reason": "Runtime or missing state translations"})
            return
        rows = list(states.values())
        if any(not isinstance(row, dict) for row in rows):
            self.problems.append({"path": self.path, "line": node.start_point.row + 1, "reason": "Unsupported state table shape"})
            return
        self.facts.append({"sensorType": sensor_type, "oid": oid, "states": rows, "path": self.path,
                           "line": node.start_point.row + 1, "context": dict(self.context),
                           "conditions": deepcopy(env.get("@conditions", []))})

    def block(self, node, contexts, depth=0):
        self.step()
        if depth > 64 or len(contexts) > 64:
            raise LimitExceeded("PHP branch/depth limit")
        if node is None:
            return contexts
        kind = node.type
        if kind in ("program", "compound_statement", "declaration_list"):
            for child in node.named_children:
                contexts = self.block(child, contexts, depth + 1)
            return contexts
        if kind == "expression_statement":
            for env in contexts:
                if node.named_children:
                    self.expr(node.named_children[0], env)
            return contexts
        if kind in ("if_statement", "else_if_clause"):
            results = []
            remaining = contexts
            dropped = False
            for clause in [node, *node.children_by_field_name("alternative")]:
                following = []
                for env in remaining:
                    condition = self.expr(clause.child_by_field_name("condition"), env) if clause.type != "else_clause" else True
                    if not known(condition) or php_truth(condition):
                        branch = self.guarded(clause.child_by_field_name("condition"), condition, env)
                        branch_results = self.block(clause.child_by_field_name("body"), [branch], depth + 1)
                        dropped = dropped or not branch_results or any(item.get("@partialFlow") is True for item in branch_results)
                        results.extend(branch_results)
                    if not known(condition) or not php_truth(condition):
                        branch = self.guarded(clause.child_by_field_name("condition"), condition, env, negate=True)
                        following.append(branch)
                remaining = following
            results.extend(remaining)
            # Deduplicate identical paths early; branches often only change descriptions.
            if not results:
                return []
            joined = {}
            for key in set().union(*(env.keys() for env in results)):
                values = [env.get(key, Unknown("Undefined " + key)) for env in results]
                if key == "@conditions":
                    if dropped:
                        alternatives = list({repr(env.get(key, [])): env.get(key, []) for env in results}.values())
                        joined[key] = deepcopy(alternatives[0]) if len(alternatives) == 1 else [{"any": [{"all": branch} if branch else True for branch in alternatives]}]
                    else:
                        joined[key] = deepcopy(contexts[0].get(key, []))
                elif key == "@states":
                    states = {}
                    for name in set().union(*(value.keys() for value in values if isinstance(value, dict))):
                        alternatives = [value.get(name, Unknown("Conditional state registration")) if isinstance(value, dict) else Unknown("Conditional state registration") for value in values]
                        states[name] = alternatives[0] if all(repr(value) == repr(alternatives[0]) for value in alternatives) else Unknown("Conditional state registration")
                    joined[key] = states
                else:
                    sensors = [value for value in values if isinstance(value, dict) and "@sensor" in value]
                    if any(value.get("@translated") for value in sensors):
                        self.unfinished.update(value["@id"] for value in sensors if self.untranslated(value))
                    joined[key] = values[0] if all(repr(value) == repr(values[0]) for value in values) else Unknown("Conditional value " + key)
            if dropped:
                joined["@partialFlow"] = True
            return [joined]
        if kind == "else_clause":
            return self.block(node.child_by_field_name("body"), contexts, depth + 1)
        if kind == "for_statement":
            output = []
            for original in contexts:
                env = deepcopy(original)
                self.expr(node.child_by_field_name("initialize"), env)
                for _ in range(1024):
                    condition = self.expr(node.child_by_field_name("condition"), env)
                    if not known(condition):
                        self.problems.append({"path": self.path, "line": node.start_point.row + 1,
                                              "reason": "Runtime for-loop bounds"})
                        break
                    if not php_truth(condition):
                        output.append(env)
                        break
                    following = self.block(node.child_by_field_name("body"), [env], depth + 1)
                    if not following:
                        # Break/return control flow cannot safely propagate a value.
                        self.problems.append({"path": self.path, "line": node.start_point.row + 1, "reason": "Loop control flow requires scope analysis"})
                        break
                    env = following[0]
                    self.expr(node.child_by_field_name("update"), env)
                else:
                    raise LimitExceeded("PHP static loop size limit")
            return output
        if kind == "switch_statement":
            output = []
            cases = node.child_by_field_name("body").named_children
            for env in contexts:
                value = self.expr(node.child_by_field_name("condition"), env)
                if not known(value):
                    self.problems.append({"path": self.path, "line": node.start_point.row + 1,
                                          "reason": "Runtime switch selector"})
                    continue
                selected, default = None, None
                for index, case in enumerate(cases):
                    if case.type == "default_statement":
                        default = index
                    elif case.type == "case_statement":
                        test = self.expr(case.child_by_field_name("value"), env)
                        # PHP switch uses loose equality. Only compare values whose
                        # numeric/string conversion is unambiguous.
                        equal = type(test) is type(value) and test == value
                        coerced = False
                        if type(value) is int and isinstance(test, str) and re.fullmatch(r"[+-]?[0-9]+", test):
                            equal = value == int(test)
                            coerced = True
                        if type(test) is int and isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+", value):
                            equal = test == int(value)
                            coerced = True
                        if not known(test):
                            raise ValueError("Runtime switch case")
                        if isinstance(value, dict) or type(value) is not type(test) and not coerced or isinstance(value, str) and isinstance(test, str) and value != test and numeric_string(value) and numeric_string(test):
                            raise ValueError("Unsupported PHP switch coercion")
                        if equal:
                            selected = index
                            break
                selected = default if selected is None else selected
                active = [env]
                stop = False
                for case in cases[selected:] if selected is not None else []:
                    value_node = case.child_by_field_name("value")
                    for statement in case.named_children:
                        if statement == value_node:
                            continue
                        if statement.type == "break_statement":
                            if statement.named_children:
                                raise ValueError("Unsupported multi-level PHP break")
                            stop = True
                            break
                        active = self.block(statement, active, depth + 1)
                    if stop or not active:
                        break
                output.extend(active)
            return output
        if kind == "foreach_statement":
            values = node.named_children
            output = []
            for original in contexts:
                collection = self.expr(values[0], original)
                snmp = isinstance(collection, Unknown) and collection.origin == "snmp-table"
                entries = list(collection.items()) if isinstance(collection, dict) else [(Unknown("index", "snmp-index" if snmp else None), Unknown("row", "snmp-row" if snmp else None))]
                if len(entries) > 1024:
                    raise LimitExceeded("PHP static loop size limit")
                stale = {name: Unknown("Loop-carried value " + name) for name in self.reassigned(node, original) if name in original and name != "$device"}
                if values[1].type == "by_ref" or values[1].type == "pair" and values[1].named_children[-1].type == "by_ref":
                    stale[self.text(values[0])] = Unknown("Array changed by reference")
                for position, (key, value) in enumerate(entries):
                    env = deepcopy(original)
                    if position or not isinstance(collection, dict):
                        env.update(stale)
                    binding = values[1]
                    if binding.type == "pair":
                        self.assign(binding.named_children[0], key, env)
                        self.assign(binding.named_children[1], value, env)
                    else:
                        self.assign(binding, value, env)
                    following = self.block(node.child_by_field_name("body"), [env], depth + 1)
                    if not following:
                        self.problems.append({"path": self.path, "line": node.start_point.row + 1, "reason": "Loop control flow requires scope analysis"})
                        break
                else:
                    output.append({**original, **stale} if entries else original)
            return output
        if kind in ("class_declaration", "trait_declaration", "method_declaration", "function_definition", "namespace_definition"):
            # An OS class mostly discovers other things. Constructs in those methods
            # must not count as sensor omissions and hold up a release.
            if kind == "method_declaration" and not self.routing and not STATE_MARKER.search(self.text(node)):
                return contexts
            if kind == "method_declaration" and self.text(node.child_by_field_name("name")).lower() in self.overridden:
                return contexts
            body = node.child_by_field_name("body")
            if body:
                self.block(body, [deepcopy(env) for env in contexts], depth + 1)
            return contexts
        if kind in ("break_statement", "continue_statement", "return_statement"):
            if kind == "return_statement":
                for env in contexts:
                    value = self.expr(node.named_children[0], env) if node.named_children else None
                    if self.untranslated(value):
                        self.unfinished.add(value["@id"])
                    if self.returns:
                        self.returns[-1].append(value)
            return []
        if kind == "unset_statement":
            for env in contexts:
                for child in node.named_children:
                    if child.type == "variable_name":
                        env.pop(self.text(child), None)
            return contexts
        if kind in ("php_tag", "comment", "namespace_use_declaration", "echo_statement", "property_declaration",
                    "use_declaration", "const_declaration"):
            return contexts
        self.problems.append({"path": self.path, "line": node.start_point.row + 1, "reason": "Unsupported PHP statement: " + kind})
        # An unsupported statement may change any local/table. Preserve device
        # context but never reuse a stale literal after skipping unknown code.
        return [{"$device": env.get("$device"), "@states": {}, "@conditions": env.get("@conditions", [])} for env in contexts]

    def analyse(self, source):
        if len(source) > 2 * 1024 * 1024:
            raise LimitExceeded("PHP source size limit")
        parser = Parser(Language(tree_sitter_php.language_php()))
        tree = parser.parse(source)
        root = tree.root_node
        if root.has_error or root.descendant_count > 200000:
            raise ValueError("Unsupported PHP syntax or syntax-tree size")
        device = DeviceValues({name: Unknown("$device[" + name + "]", "device:" + name) for name in ("os", "os_group", "hardware", "version", "sysObjectID")})
        device.update(self.context)
        self.members(root)
        self.block(root, [{"$device": device, "@states": {}, "@conditions": []}])
        incomplete = {node.start_byte: node for key, node in self.sensors.items() if key not in self.translated or key in self.unfinished}
        for _, node in sorted(incomplete.items()):
            self.problem(node, "State sensor without static translations")
        return self.facts, self.problems
