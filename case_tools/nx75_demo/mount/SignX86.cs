using System;
using System.IO;
using System.Reflection;
using System.Linq;

internal static class SignX86
{
    public static int Main(string[] args)
    {
        if (args.Length < 2)
        {
            Console.Error.WriteLine("Usage: SignX86.exe <SignLibrary.exe> <signer arguments>");
            return 2;
        }
        string signer = Path.GetFullPath(args[0]);
        string home = Path.GetDirectoryName(signer);
        AppDomain.CurrentDomain.AssemblyResolve += (sender, request) =>
        {
            string filename = new AssemblyName(request.Name).Name + ".dll";
            string path = Path.Combine(home, "managed", filename);
            return File.Exists(path) ? Assembly.LoadFrom(path) : null;
        };
        return Run(signer, args.Skip(1).ToArray());
    }

    static int Run(string signer, string[] args)
    {
        object result = Assembly.LoadFrom(signer).EntryPoint.Invoke(null, new object[] { args });
        return result is int ? (int)result : 0;
    }
}
