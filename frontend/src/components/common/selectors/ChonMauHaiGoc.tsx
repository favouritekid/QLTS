import { Command as CommandPrimitive } from "cmdk";

export function ChonMauHaiGoc() {
  return (
    <div>
      <CommandPrimitive>
        <CommandPrimitive.List>
          <CommandPrimitive.Item value="a">A</CommandPrimitive.Item>
        </CommandPrimitive.List>
      </CommandPrimitive>
      <CommandPrimitive>
        <CommandPrimitive.Item value="b">B</CommandPrimitive.Item>
      </CommandPrimitive>
    </div>
  );
}
