using System.ServiceModel;

namespace Calc.Host
{
    [ServiceContract]
    public interface IGreeter
    {
        [OperationContract]
        string Hello(string name);
    }
}
